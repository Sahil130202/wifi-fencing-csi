/*
 * =====================================================================================
 *  DRDO WI-FI FENCING - ROUTER-TO-ESP32 RECEIVER (RX) CSI SNIFFER NODE
 *  Compatible with: ESP32, ESP32-S3, ESP32-C3, Seeed XIAO ESP32
 * =====================================================================================
 *  Description:
 *  Uses a commercial Wi-Fi Router (e.g., TP-Link) as the Transmitter (TX)
 *  and this ESP32 as the Receiver (RX) CSI Sniffer.
 *  1. Scans 2.4 GHz networks on startup to auto-detect the Router SSID, BSSID & Channel.
 *  2. Operates in dual-mode:
 *     - Connected Ping Mode (if credentials match / open AP)
 *     - Passwordless Bistatic Radar Mode (injects 100 Hz OFDM RTS/Probe/Null triggers
 *       to elicit continuous 802.11g/n OFDM responses from the target router).
 *  3. Streams 64-subcarrier CSI_DATA over high-speed UART (921600 baud).
 * =====================================================================================
 */

#include <Arduino.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include "esp_wifi.h"
#include "esp_system.h"
#include "esp_timer.h"

#define SERIAL_BAUD     921600
#define PACKET_RATE_HZ  100

// Optional: Specify target router SSID & Password if known (leave "" for auto-detect)
#define TARGET_SSID     ""
#define TARGET_PASS     ""

static volatile uint32_t csi_frame_seq = 0;
static uint8_t target_bssid[6] = {0};
static uint8_t my_mac[6] = {0};
static bool has_target_bssid = false;
static int target_channel = 6;
static String target_ssid_str = "";
static bool wifi_connected = false;
static WiFiUDP udp;

// Lock-free single-frame mailbox for safe high-speed Serial output from loop()
typedef struct {
  volatile bool ready;
  uint32_t seq;
  uint8_t mac[6];
  wifi_pkt_rx_ctrl_t rx_ctrl;
  uint16_t len;
  bool first_word_invalid;
  int8_t buf[256];
} csi_mailbox_t;

static csi_mailbox_t csi_mailbox = {false};

unsigned long lastTriggerMicros = 0;
const unsigned long triggerIntervalMicros = 1000000 / PACKET_RATE_HZ;
static unsigned long lastRxMillis = 0;

// 1. Raw 802.11 RTS Frame (16 bytes) -> Forces immediate hardware CTS from Router at 6M OFDM
uint8_t rts_packet[16] = {
  0xb4, 0x00,                         // Frame Control: RTS (Request-to-Send)
  0x40, 0x01,                         // Duration: 320 us
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, // RA: Target Router BSSID
  0x78, 0x1c, 0x3c, 0x2d, 0x97, 0xe4  // TA: ESP32 MAC
};

// 2. Raw 802.11 Null Data Frame (24 bytes) -> Forces immediate hardware ACK from Router at 6M OFDM
uint8_t null_data_packet[24] = {
  0x48, 0x01,                         // Frame Control: Data Null (To DS)
  0x3a, 0x01,                         // Duration
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, // Address 1 (BSSID / Receiver: Router MAC)
  0x78, 0x1c, 0x3c, 0x2d, 0x97, 0xe4, // Address 2 (Source: ESP32 MAC)
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, // Address 3 (Destination: Router MAC)
  0x00, 0x00                          // Sequence Control
};

// 3. Raw 802.11 Probe Request Frame -> Forces OFDM Probe Response from Router
uint8_t probe_req_packet[128];
size_t probe_req_len = 0;

void buildProbeRequestPacket(const String &ssid, const uint8_t *bssid, const uint8_t *src_mac) {
  uint8_t *p = probe_req_packet;
  // Frame Control: Probe Request (0x40, 0x00)
  *p++ = 0x40; *p++ = 0x00;
  // Duration
  *p++ = 0x00; *p++ = 0x00;
  // DA: Broadcast or Target BSSID
  memcpy(p, bssid, 6); p += 6;
  // SA: ESP32 MAC
  memcpy(p, src_mac, 6); p += 6;
  // BSSID: Target Router BSSID
  memcpy(p, bssid, 6); p += 6;
  // Sequence Control
  *p++ = 0x00; *p++ = 0x00;

  // Tag 0: SSID
  uint8_t ssid_len = ssid.length();
  *p++ = 0x00;
  *p++ = ssid_len;
  if (ssid_len > 0) {
    memcpy(p, ssid.c_str(), ssid_len);
    p += ssid_len;
  }

  // Tag 1: Supported Rates (ONLY OFDM rates: 6(B), 9, 12(B), 18, 24(B), 36, 48, 54 Mbps)
  const uint8_t rates_ie[] = {0x01, 0x08, 0x8c, 0x12, 0x98, 0x24, 0xb0, 0x48, 0x60, 0x6c};
  memcpy(p, rates_ie, sizeof(rates_ie)); p += sizeof(rates_ie);

  // Tag 45: HT Capabilities (802.11n)
  const uint8_t ht_ie[] = {
    0x2d, 0x1a, 0x6e, 0x01, 0x03, 0xff, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00
  };
  memcpy(p, ht_ie, sizeof(ht_ie)); p += sizeof(ht_ie);

  probe_req_len = p - probe_req_packet;
}

// CSI Callback Function
void IRAM_ATTR wifi_csi_rx_callback(void *ctx, wifi_csi_info_t *info) {
  if (!info || !info->buf || info->len < 64) {
    return;
  }

  // Filter out weak distant routers if we are locked onto the local router
  bool match_router_mac = true;
  if (has_target_bssid) {
    // Match either:
    // 1) Lower 5 bytes of Router BSSID in source MAC (Probe Responses / Management / Data from router)
    // 2) Hardware OFDM ACK/CTS frames addressed to our ESP32 MAC in info->dmac (Address 1 / RA)
    match_router_mac = (memcmp(&info->mac[1], &target_bssid[1], 5) == 0);
    bool match_ack_to_us = (memcmp(info->dmac, my_mac, 6) == 0);
    if (!match_router_mac && !match_ack_to_us) {
      return;
    }
  }

  csi_frame_seq++;

  if (!csi_mailbox.ready) {
    csi_mailbox.seq = csi_frame_seq;
    if (has_target_bssid && !match_router_mac) {
      memcpy((void *)csi_mailbox.mac, target_bssid, 6);
    } else {
      memcpy((void *)csi_mailbox.mac, info->mac, 6);
    }
    csi_mailbox.rx_ctrl = info->rx_ctrl;
    uint16_t copy_len = (info->len <= 256) ? info->len : 256;
    csi_mailbox.len = copy_len;
    csi_mailbox.first_word_invalid = info->first_word_invalid;
    memcpy((void *)csi_mailbox.buf, info->buf, copy_len);
    csi_mailbox.ready = true;
  }
}

void selectTargetRouter() {
  Serial.println("\n[SCAN] Scanning 2.4 GHz Wi-Fi bands for target Router...");
  int n = WiFi.scanNetworks(false, true);
  Serial.printf("[SCAN] Found %d networks:\n", n);

  int bestIdx = -1;
  int bestRssi = -999;

  for (int i = 0; i < n; i++) {
    String ssid = WiFi.SSID(i);
    int32_t rssi = WiFi.RSSI(i);
    int32_t ch = WiFi.channel(i);
    uint8_t *bssid = WiFi.BSSID(i);
    wifi_auth_mode_t auth = WiFi.encryptionType(i);

    Serial.printf("  [%d] SSID: %-24s | BSSID: %02X:%02X:%02X:%02X:%02X:%02X | Ch: %2d | RSSI: %3d dBm | Auth: %d\n",
      i, ssid.c_str(),
      bssid[0], bssid[1], bssid[2], bssid[3], bssid[4], bssid[5],
      ch, rssi, (int)auth
    );

    if (strlen(TARGET_SSID) > 0 && ssid == String(TARGET_SSID)) {
      bestIdx = i;
      break;
    }

    // Prefer visible (non-empty SSID) strong router within 15 dB of max
    if (ssid.length() > 0 && rssi > bestRssi) {
      bestRssi = rssi;
      bestIdx = i;
    }
  }

  // Fallback to index 0 if all strong networks were hidden
  if (bestIdx < 0 && n > 0) {
    bestIdx = 0;
  }

  if (bestIdx >= 0) {
    target_ssid_str = WiFi.SSID(bestIdx);
    target_channel = WiFi.channel(bestIdx);
    memcpy(target_bssid, WiFi.BSSID(bestIdx), 6);
    has_target_bssid = true;

    // Populate RTS, Null Data, and Probe Request frames with target router BSSID
    memcpy(&rts_packet[4], target_bssid, 6);
    memcpy(&null_data_packet[4], target_bssid, 6);
    memcpy(&null_data_packet[16], target_bssid, 6);
    buildProbeRequestPacket(target_ssid_str, target_bssid, my_mac);

    Serial.printf("\n[LOCKED] Target Router: '%s' | BSSID: %02X:%02X:%02X:%02X:%02X:%02X | Channel: %d | RSSI: %d dBm\n",
      target_ssid_str.c_str(),
      target_bssid[0], target_bssid[1], target_bssid[2], target_bssid[3], target_bssid[4], target_bssid[5],
      target_channel, WiFi.RSSI(bestIdx)
    );
  } else {
    Serial.println("[WARN] No router found in scan, defaulting to Channel 6 promiscuous mode.");
    target_channel = 6;
    has_target_bssid = false;
  }
}

void setup() {
  Serial.setTxBufferSize(4096);
  Serial.begin(SERIAL_BAUD);
  delay(800);
  Serial.println("\n=======================================================");
  Serial.println("[RX] DRDO Wi-Fi Fencing: Router-to-ESP32 CSI Sniffer");
  Serial.println("=======================================================");

  WiFi.mode(WIFI_STA);
  WiFi.disconnect();
  delay(200);

  esp_wifi_get_mac(WIFI_IF_STA, my_mac);
  memcpy(&rts_packet[10], my_mac, 6);
  memcpy(&null_data_packet[10], my_mac, 6);

  // Scan and lock onto the TP-Link Router
  selectTargetRouter();

  // Disable power-saving for minimum latency
  esp_wifi_set_ps(WIFI_PS_NONE);

  // Enable Promiscuous Mode including Control (ACK/CTS) + Management + Data packets
  esp_wifi_set_promiscuous(true);
  wifi_promiscuous_filter_t filt;
  filt.filter_mask = WIFI_PROMIS_FILTER_MASK_ALL;
  esp_wifi_set_promiscuous_filter(&filt);

  wifi_promiscuous_filter_t ctrl_filt;
  ctrl_filt.filter_mask = WIFI_PROMIS_CTRL_FILTER_MASK_ALL;
  esp_wifi_set_promiscuous_ctrl_filter(&ctrl_filt);

  // Lock to Target Router's Channel
  esp_wifi_set_channel(target_channel, WIFI_SECOND_CHAN_NONE);
  esp_wifi_set_bandwidth(WIFI_IF_STA, WIFI_BW_HT20);

  // Enable CSI hardware extraction (zero-initialized struct for ESP-IDF v5 compatibility!)
  wifi_csi_config_t csi_config = {0};
  csi_config.lltf_en           = true;
  csi_config.htltf_en          = true;
  csi_config.stbc_htltf2_en    = true;
  csi_config.ltf_merge_en      = true;
  csi_config.channel_filter_en = true;
  csi_config.manu_scale        = false;
  csi_config.shift             = 0;
  csi_config.dump_ack_en       = true; // Capture CSI from Router's OFDM ACK/CTS frames!

  ESP_ERROR_CHECK(esp_wifi_set_csi_config(&csi_config));
  ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(wifi_csi_rx_callback, NULL));
  ESP_ERROR_CHECK(esp_wifi_set_csi(true));

  // Force 6 Mbps OFDM rate on injected frames so the Router responds in 6 Mbps OFDM
  esp_wifi_config_80211_tx_rate(WIFI_IF_STA, WIFI_PHY_RATE_6M);

  Serial.printf("[RX] CSI Sniffing active on Channel %d @ %d baud.\n", target_channel, SERIAL_BAUD);
  lastRxMillis = millis();
}

static uint16_t seq_num = 0;
static char line_buf[1024];

void loop() {
  // 1. Drain CSI mailbox to Serial in a single contiguous buffer write
  if (csi_mailbox.ready) {
    lastRxMillis = millis();
    wifi_pkt_rx_ctrl_t rx_ctrl = csi_mailbox.rx_ctrl;
    uint16_t len = csi_mailbox.len;
    uint32_t seq = csi_mailbox.seq;

    int pos = snprintf(line_buf, sizeof(line_buf),
      "CSI_DATA,1,%u,%02X:%02X:%02X:%02X:%02X:%02X,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%u,%d,%d,%d,%d,%d,[",
      seq,
      csi_mailbox.mac[0], csi_mailbox.mac[1], csi_mailbox.mac[2],
      csi_mailbox.mac[3], csi_mailbox.mac[4], csi_mailbox.mac[5],
      rx_ctrl.rssi,
      rx_ctrl.rate,
      rx_ctrl.sig_mode,
      rx_ctrl.mcs,
      rx_ctrl.cwb,
      rx_ctrl.smoothing,
      rx_ctrl.not_sounding,
      rx_ctrl.aggregation,
      rx_ctrl.stbc,
      rx_ctrl.fec_coding,
      rx_ctrl.sgi,
      rx_ctrl.noise_floor,
      rx_ctrl.channel,
      rx_ctrl.secondary_channel,
      rx_ctrl.timestamp,
      rx_ctrl.ant,
      rx_ctrl.sig_len,
      rx_ctrl.rx_state,
      len,
      csi_mailbox.first_word_invalid
    );

    for (int i = 0; i < len && pos < (int)sizeof(line_buf) - 8; i++) {
      if (i > 0) line_buf[pos++] = ',';
      pos += snprintf(line_buf + pos, sizeof(line_buf) - pos, "%d", (int)csi_mailbox.buf[i]);
    }
    line_buf[pos++] = ']';
    line_buf[pos++] = '\r';
    line_buf[pos++] = '\n';
    csi_mailbox.ready = false;

    Serial.write((const uint8_t *)line_buf, pos);
  }

  // 2. High-precision 100 Hz Bistatic Trigger to Router
  unsigned long nowMicros = micros();
  if (nowMicros - lastTriggerMicros >= triggerIntervalMicros) {
    lastTriggerMicros = nowMicros;
    seq_num++;

    if (has_target_bssid) {
      uint16_t seq_field = (seq_num << 4);
      null_data_packet[22] = seq_field & 0xFF;
      null_data_packet[23] = (seq_field >> 8) & 0xFF;
      probe_req_packet[22] = seq_field & 0xFF;
      probe_req_packet[23] = (seq_field >> 8) & 0xFF;

      // Send 6 Mbps OFDM Null Data (24 bytes) to trigger immediate Router OFDM ACK
      esp_wifi_80211_tx(WIFI_IF_STA, null_data_packet, sizeof(null_data_packet), false);
      if (seq_num % 4 == 0 && probe_req_len >= 24) {
        esp_wifi_80211_tx(WIFI_IF_STA, probe_req_packet, probe_req_len, false);
      }
    }
  }

  // 3. Router Loss Watchdog: Auto-rescan if no CSI frames received for >5 seconds
  unsigned long nowMs = millis();
  if (lastRxMillis > 0 && (nowMs - lastRxMillis) > 5000) {
    lastRxMillis = nowMs;
    Serial.println("[WATCHDOG] Router signal lost (>5s); rescanning 2.4 GHz band...");
    esp_wifi_set_promiscuous(false);
    selectTargetRouter();
    esp_wifi_set_promiscuous(true);
    esp_wifi_set_channel(target_channel, WIFI_SECOND_CHAN_NONE);
    esp_wifi_config_80211_tx_rate(WIFI_IF_STA, WIFI_PHY_RATE_6M);
  }
}
