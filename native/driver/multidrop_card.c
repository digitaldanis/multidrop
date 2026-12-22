/* SPDX-License-Identifier: MIT */
/*
 * MultiDrop's driver for the Wi-Fi card: it lets one program with system
 * rights read and write the card's registers, and stops the card when that
 * program goes away. It runs in user mode (UMDF 2), so a mistake in it cannot
 * crash Windows, and Windows accepts it without Microsoft's signature. It
 * knows nothing about the chip: no DMA, no interrupts, no firmware.
 *
 * Based on the register proxy of winawdl (https://github.com/raph559/winawdl,
 * driver/regproxy, Copyright (c) 2026 Raphael Richaud, MIT) with the changes of
 * mtdrop (https://github.com/jp10b/mtdrop): the largest memory window instead
 * of the first one, and waits in the stop list.
 */

/* windows.h and ntstatus.h both define the common status codes. */
#define WIN32_NO_STATUS
#include <windows.h>
#undef WIN32_NO_STATUS
#include "multidrop_card_ioctl.h"
#include <ntstatus.h>
#include <wdf.h>

/* The register window is 1 MiB (MT7921 family) or 2 MiB (MT7925); the cards' other
 * memory resources are a few KiB. */
#define MIN_BAR_LEN 0x100000u

typedef struct _DEVICE_CONTEXT {
  PVOID bar; /* pseudo base address, only valid for the WDF register macros */
  SIZE_T bar_len;
  PHYSICAL_ADDRESS bar_phys;
  CARD_OP close_ops[CARD_MAX_CLOSE_OPS];
  size_t close_op_count;
  BOOLEAN client_open;
} DEVICE_CONTEXT;
WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(DEVICE_CONTEXT, GetCtx)

DRIVER_INITIALIZE DriverEntry;
EVT_WDF_DRIVER_DEVICE_ADD CardEvtDeviceAdd;
EVT_WDF_DEVICE_PREPARE_HARDWARE CardEvtPrepareHardware;
EVT_WDF_DEVICE_RELEASE_HARDWARE CardEvtReleaseHardware;
EVT_WDF_IO_QUEUE_IO_DEVICE_CONTROL CardEvtIoDeviceControl;
EVT_WDF_DEVICE_FILE_CREATE CardEvtFileCreate;
EVT_WDF_FILE_CLEANUP CardEvtFileCleanup;

NTSTATUS DriverEntry(PDRIVER_OBJECT DriverObject,
                     PUNICODE_STRING RegistryPath) {
  WDF_DRIVER_CONFIG cfg;
  WDF_DRIVER_CONFIG_INIT(&cfg, CardEvtDeviceAdd);
  return WdfDriverCreate(DriverObject, RegistryPath, WDF_NO_OBJECT_ATTRIBUTES,
                         &cfg, WDF_NO_HANDLE);
}

NTSTATUS CardEvtDeviceAdd(WDFDRIVER Driver, PWDFDEVICE_INIT DeviceInit) {
  UNREFERENCED_PARAMETER(Driver);

  WDF_PNPPOWER_EVENT_CALLBACKS pnp;
  WDF_PNPPOWER_EVENT_CALLBACKS_INIT(&pnp);
  pnp.EvtDevicePrepareHardware = CardEvtPrepareHardware;
  pnp.EvtDeviceReleaseHardware = CardEvtReleaseHardware;
  WdfDeviceInitSetPnpPowerEventCallbacks(DeviceInit, &pnp);

  WDF_FILEOBJECT_CONFIG files;
  WDF_FILEOBJECT_CONFIG_INIT(&files, CardEvtFileCreate, WDF_NO_EVENT_CALLBACK,
                             CardEvtFileCleanup);
  WdfDeviceInitSetFileObjectConfig(DeviceInit, &files,
                                   WDF_NO_OBJECT_ATTRIBUTES);

  /* Device scope serializes the queue against file cleanup, so the close ops
   * never race a batch still in flight from a dying client. */
  WDF_OBJECT_ATTRIBUTES attr;
  WDF_OBJECT_ATTRIBUTES_INIT_CONTEXT_TYPE(&attr, DEVICE_CONTEXT);
  attr.SynchronizationScope = WdfSynchronizationScopeDevice;
  WDFDEVICE dev;
  NTSTATUS st = WdfDeviceCreate(&DeviceInit, &attr, &dev);
  if (!NT_SUCCESS(st)) return st;

  st = WdfDeviceCreateDeviceInterface(dev, &GUID_DEVINTERFACE_MULTIDROP_CARD,
                                      NULL);
  if (!NT_SUCCESS(st)) return st;

  WDF_IO_QUEUE_CONFIG queue;
  WDF_IO_QUEUE_CONFIG_INIT_DEFAULT_QUEUE(&queue, WdfIoQueueDispatchSequential);
  queue.EvtIoDeviceControl = CardEvtIoDeviceControl;
  return WdfIoQueueCreate(dev, &queue, WDF_NO_OBJECT_ATTRIBUTES, WDF_NO_HANDLE);
}

NTSTATUS CardEvtPrepareHardware(WDFDEVICE Device, WDFCMRESLIST Raw,
                              WDFCMRESLIST Translated) {
  UNREFERENCED_PARAMETER(Raw);
  DEVICE_CONTEXT *ctx = GetCtx(Device);
  ULONG count = WdfCmResourceListGetCount(Translated);

  PCM_PARTIAL_RESOURCE_DESCRIPTOR best = NULL;
  for (ULONG i = 0; i < count; i++) {
    PCM_PARTIAL_RESOURCE_DESCRIPTOR res =
        WdfCmResourceListGetDescriptor(Translated, i);
    if (!res || res->Type != CmResourceTypeMemory) continue;
    if (res->u.Memory.Length < MIN_BAR_LEN) continue;
    if (!best || res->u.Memory.Length > best->u.Memory.Length) best = res;
  }
  if (!best) return STATUS_DEVICE_CONFIGURATION_ERROR;

  NTSTATUS st = WdfDeviceMapIoSpace(Device, best->u.Memory.Start,
                                    best->u.Memory.Length, MmNonCached,
                                    &ctx->bar);
  if (!NT_SUCCESS(st)) return st;
  ctx->bar_len = best->u.Memory.Length;
  ctx->bar_phys = best->u.Memory.Start;
  return STATUS_SUCCESS;
}

static BOOLEAN op_is_valid(const CARD_OP *op, SIZE_T bar_len) {
  if (op->kind == CARD_DELAY) return op->value <= CARD_MAX_DELAY_MS;
  if (op->width != 1 && op->width != 2 && op->width != 4) return FALSE;
  if (op->kind > CARD_DELAY) return FALSE;
  if (op->offset & (op->width - 1u)) return FALSE;
  return (SIZE_T)op->offset + op->width <= bar_len;
}

static ULONG read_reg(WDFDEVICE dev, PUCHAR reg, UCHAR width) {
  if (width == 4) return WDF_READ_REGISTER_ULONG(dev, (PULONG)reg);
  if (width == 2) return WDF_READ_REGISTER_USHORT(dev, (PUSHORT)reg);
  return WDF_READ_REGISTER_UCHAR(dev, reg);
}

static void write_reg(WDFDEVICE dev, PUCHAR reg, UCHAR width, ULONG value) {
  if (width == 4)
    WDF_WRITE_REGISTER_ULONG(dev, (PULONG)reg, value);
  else if (width == 2)
    WDF_WRITE_REGISTER_USHORT(dev, (PUSHORT)reg, (USHORT)value);
  else
    WDF_WRITE_REGISTER_UCHAR(dev, reg, (UCHAR)value);
}

static void run_op(WDFDEVICE dev, PUCHAR reg, CARD_OP *op) {
  switch (op->kind) {
  case CARD_READ:
    op->value = read_reg(dev, reg, op->width);
    break;
  case CARD_WRITE:
    write_reg(dev, reg, op->width, op->value);
    break;
  case CARD_SET_BITS:
    write_reg(dev, reg, op->width, read_reg(dev, reg, op->width) | op->value);
    break;
  case CARD_DELAY:
    Sleep(op->value);
    break;
  default:
    write_reg(dev, reg, op->width, read_reg(dev, reg, op->width) & ~op->value);
    break;
  }
}

/* The list a client left with us: stops the card's DMA. */
static void run_close_ops(WDFDEVICE dev, DEVICE_CONTEXT *ctx) {
  for (size_t i = 0; ctx->bar && i < ctx->close_op_count; i++) {
    CARD_OP *op = &ctx->close_ops[i];
    run_op(dev, (PUCHAR)ctx->bar + (op->kind == CARD_DELAY ? 0 : op->offset),
           op);
  }
  ctx->close_op_count = 0;
}

/* Windows takes the card away, perhaps while a client still has it open. */
NTSTATUS CardEvtReleaseHardware(WDFDEVICE Device, WDFCMRESLIST Translated) {
  UNREFERENCED_PARAMETER(Translated);
  DEVICE_CONTEXT *ctx = GetCtx(Device);
  run_close_ops(Device, ctx);
  if (ctx->bar) {
    WdfDeviceUnmapIoSpace(Device, ctx->bar, ctx->bar_len);
    ctx->bar = NULL;
    ctx->bar_len = 0;
  }
  return STATUS_SUCCESS;
}

static NTSTATUS run_batch(WDFDEVICE dev, const DEVICE_CONTEXT *ctx,
                          CARD_OP *ops, size_t count) {
  /* Reject the whole batch before any op touches hardware. */
  for (size_t i = 0; i < count; i++)
    if (!op_is_valid(&ops[i], ctx->bar_len)) return STATUS_INVALID_PARAMETER;

  for (size_t i = 0; i < count; i++)
    run_op(dev, (PUCHAR)ctx->bar + (ops[i].kind == CARD_DELAY ? 0 : ops[i].offset), &ops[i]);
  return STATUS_SUCCESS;
}

static NTSTATUS handle_get_info(WDFDEVICE dev, const DEVICE_CONTEXT *ctx,
                                WDFREQUEST request, size_t *written) {
  CARD_INFO *info = NULL;
  NTSTATUS st = WdfRequestRetrieveOutputBuffer(request, sizeof(*info),
                                               (PVOID *)&info, NULL);
  if (!NT_SUCCESS(st)) return st;

  info->version = CARD_DRIVER_VERSION;
  info->bar_len = (unsigned int)ctx->bar_len;
  info->bar_phys = (unsigned long long)ctx->bar_phys.QuadPart;
  info->direct_mapped =
      ctx->bar && WdfDeviceGetHardwareRegisterMappedAddress(dev, ctx->bar);
  *written = sizeof(*info);
  return STATUS_SUCCESS;
}

static NTSTATUS handle_batch(WDFDEVICE dev, const DEVICE_CONTEXT *ctx,
                             WDFREQUEST request, size_t *written) {
  CARD_OP *in = NULL, *ops = NULL;
  size_t in_len = 0, out_len = 0;
  NTSTATUS st = WdfRequestRetrieveInputBuffer(request, sizeof(*in),
                                              (PVOID *)&in, &in_len);
  if (!NT_SUCCESS(st)) return st;
  st = WdfRequestRetrieveOutputBuffer(request, sizeof(*ops), (PVOID *)&ops,
                                      &out_len);
  if (!NT_SUCCESS(st)) return st;

  size_t count = in_len / sizeof(*ops);
  if (!ctx->bar) return STATUS_DEVICE_NOT_READY;
  if (count > CARD_MAX_OPS || in_len % sizeof(*ops) || out_len < in_len)
    return STATUS_INVALID_PARAMETER;

  /* UMDF gives METHOD_BUFFERED requests separate input and output buffers,
   * unlike KMDF, so results have to be written to the output copy. */
  RtlMoveMemory(ops, in, in_len);
  st = run_batch(dev, ctx, ops, count);
  if (NT_SUCCESS(st)) *written = in_len;
  return st;
}

static NTSTATUS handle_set_close_ops(DEVICE_CONTEXT *ctx, WDFREQUEST request,
                                     size_t in_len) {
  if (in_len == 0) {
    ctx->close_op_count = 0;
    return STATUS_SUCCESS;
  }
  CARD_OP *ops = NULL;
  NTSTATUS st = WdfRequestRetrieveInputBuffer(request, sizeof(*ops),
                                              (PVOID *)&ops, &in_len);
  if (!NT_SUCCESS(st)) return st;

  size_t count = in_len / sizeof(*ops);
  if (count > CARD_MAX_CLOSE_OPS || in_len % sizeof(*ops))
    return STATUS_INVALID_PARAMETER;
  for (size_t i = 0; i < count; i++)
    if (!op_is_valid(&ops[i], ctx->bar_len) || ops[i].kind == CARD_READ)
      return STATUS_INVALID_PARAMETER;

  RtlCopyMemory(ctx->close_ops, ops, in_len);
  ctx->close_op_count = count;
  return STATUS_SUCCESS;
}

VOID CardEvtIoDeviceControl(WDFQUEUE Queue, WDFREQUEST Request, size_t OutLen,
                          size_t InLen, ULONG Code) {
  UNREFERENCED_PARAMETER(OutLen);
  WDFDEVICE dev = WdfIoQueueGetDevice(Queue);
  DEVICE_CONTEXT *ctx = GetCtx(dev);
  NTSTATUS st = STATUS_INVALID_DEVICE_REQUEST;
  size_t written = 0;

  if (Code == IOCTL_CARD_INFO)
    st = handle_get_info(dev, ctx, Request, &written);
  else if (Code == IOCTL_CARD_BATCH)
    st = handle_batch(dev, ctx, Request, &written);
  else if (Code == IOCTL_CARD_SET_CLOSE_OPS)
    st = handle_set_close_ops(ctx, Request, InLen);

  WdfRequestCompleteWithInformation(Request, st, written);
}

/* One client at a time, so the close ops belong to exactly one handle. UMDF
 * has no WdfDeviceInitSetExclusive, hence the manual count. */
VOID CardEvtFileCreate(WDFDEVICE Device, WDFREQUEST Request,
                     WDFFILEOBJECT FileObject) {
  DEVICE_CONTEXT *ctx = GetCtx(Device);
  PUNICODE_STRING name = WdfFileObjectGetFileName(FileObject);
  if (name && name->Length) { /* there are no files below the card */
    WdfRequestComplete(Request, STATUS_OBJECT_NAME_NOT_FOUND);
    return;
  }
  if (ctx->client_open) {
    WdfRequestComplete(Request, STATUS_SHARING_VIOLATION);
    return;
  }
  ctx->client_open = TRUE;
  WdfRequestComplete(Request, STATUS_SUCCESS);
}

VOID CardEvtFileCleanup(WDFFILEOBJECT FileObject) {
  WDFDEVICE dev = WdfFileObjectGetDevice(FileObject);
  DEVICE_CONTEXT *ctx = GetCtx(dev);
  run_close_ops(dev, ctx);
  ctx->client_open = FALSE;
}
