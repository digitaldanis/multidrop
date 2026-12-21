/* SPDX-License-Identifier: BSD-3-Clause-Clear */
#ifndef MT7925_CHIP_CONTROL_H
#define MT7925_CHIP_CONTROL_H
#include "mcu_runtime.h"

/* Caller serializes start, MCU traffic and stop at passive level. MMIO must
 * remain mapped/powered for these calls. This does not free any allocation.
 * quiescent is meaningful only for this generation's published buffers; an
 * unsuccessful stop requires retaining them until the OS powers down/removes
 * the device. Merely disarming the software transport is not a DMA fence. */
typedef struct mt_chip {
    mt_mcu_runtime *runtime;
    uint32_t attempted, published, quiescent;
    int32_t start_error, stop_error;
} mt_chip;
MT_API int mt_chip_start(mt_chip *, mt_mcu_runtime *);
MT_API int mt_chip_stop(mt_chip *);
#endif
