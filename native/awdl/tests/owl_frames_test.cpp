/* SPDX-License-Identifier: GPL-3.0-or-later */
/* What current iPhones do with a frame, and what they want to get. The frames
 * come from OWL itself, on the side of another station. */

extern "C" {
#include "ieee80211.h"
#include "peers.h"
#include "rx.h"
#include "state.h"
#include "tx.h"
}

#include <vector>

#include "gtest/gtest.h"

namespace {

const struct ether_addr self = {{0x02, 0x11, 0x22, 0x33, 0x44, 0x55}};
const struct ether_addr phone = {{0x06, 0x66, 0x77, 0x88, 0x99, 0xaa}};

void count(struct awdl_peer *, void *data) { ++*(int *) data; }

class Frames : public ::testing::Test {
  protected:
	struct awdl_state state, sender;
	struct ieee80211_state sender_80211 = {};
	int added = 0;

	void SetUp() override {
		struct awdl_chan c44 = CHAN_OPCLASS_44;
		awdl_init_state(&state, "pc", &self, c44, clock_time_us());
		awdl_init_state(&sender, "iPhone", &phone, c44, clock_time_us());
		state.peer_cb = count;
		state.peer_cb_data = &added;
	}
	void TearDown() override {
		awdl_peers_free(state.peers.peers);
		awdl_peers_free(sender.peers.peers);
	}

	int receive(const std::vector<uint8_t> &f, std::vector<uint8_t> *packet = nullptr) {
		const struct buf *frame = buf_new_const(f.data(), f.size());
		struct buf *out[4], **cursor = &out[0];
		int result = awdl_rx(frame, &cursor, &out[4], &state);
		for (struct buf **p = &out[0]; p < cursor; p++) {
			if (packet)
				packet->assign(buf_data(*p), buf_data(*p) + buf_len(*p));
			buf_free(*p);
		}
		buf_free(frame);
		return result;
	}

	std::vector<uint8_t> mif(const std::vector<uint8_t> &tail) {
		std::vector<uint8_t> f(2048);
		f.resize(awdl_init_full_action_frame(f.data(), &sender, &sender_80211, AWDL_ACTION_MIF));
		f.insert(f.end(), tail.begin(), tail.end());
		return f;
	}

	std::vector<uint8_t> data(const struct ether_addr *to, const std::vector<uint8_t> &payload) {
		std::vector<uint8_t> f(2048);
		f.resize(awdl_init_full_data_frame(f.data(), &phone, to, payload.data(), payload.size(), &sender,
		                                   &sender_80211));
		return f;
	}
};

TEST_F(Frames, action_frame_with_two_bytes_after_the_last_tlv) {
	EXPECT_EQ(receive(mif({0x00, 0x00})), RX_OK);
	EXPECT_EQ(added, 1);
}

TEST_F(Frames, the_two_bytes_need_not_be_zero) {
	EXPECT_EQ(receive(mif({0x5a, 0xa5})), RX_OK);
	EXPECT_EQ(added, 1);
}

TEST_F(Frames, broken_tlv_at_the_end_is_still_refused) {
	EXPECT_EQ(receive(mif({0x02, 0xff, 0x00})), RX_UNEXPECTED_FORMAT);
	EXPECT_EQ(added, 0);
}

} // namespace
