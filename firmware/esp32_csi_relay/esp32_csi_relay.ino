/*
 * =====================================================================================
 *  DRDO WI-FI FENCING - UNIVERSAL ESP-NOW WIRELESS RELAY + USB GATEWAY (RX1 + RX2)
 *  Compatible with: ESP32, ESP32-S3, ESP32-C3, Seeed XIAO ESP32
 * =====================================================================================
 *  Auto-Role Architecture (Flash exact same binary to BOTH boards!):
 *  - Board 1 (MAC 78:1C:3C:2D:2C:D0 -> RX1): USB Gateway + 65 Hz OFDM Trigger + ESP-NOW RX.
 *  - Board 2 (MAC 2C:BC:BB:92:ED:B8 -> RX2): Wireless Remote Sniffer + ESP-NOW TX -> RX1.
 *
 *  Bypasses Router Guest-Network AP Isolation, needs zero Wi-Fi passwords,
 *  and streams BOTH sectors ("CSI_DATA,RX1,..." and "CSI_DATA,RX2,...") over RX1's USB!
 * =====================================================================================
 */

#include <Arduino.h>
#include <WiFi.h>
#include <esp_now.h>
#include "esp_wifi.h"

#define SERIAL_BAUD      921600
#define TRIGGER_RATE_HZ  65
#define TARGET_SSID      "Udgatalab2.4"  // Pin to TP-Link AC1750 (ignores phone hotspots)

static const uint8_t RX1_MAC[6] = {0x78, 0x1C, 0x3C, 0x2D, 0x2C, 0xD0};
static const uint8_t RX2_MAC[6] = {0x2C, 0xBC, 0xBB, 0x92, 0xED, 0xB8};

static uint8_t my_mac[6] = {0};
static bool is_gateway_rx1 = false;

static uint8_t target_bssid[6] = {0};
static bool has_target_bssid = false;
static int target_channel = 6;
static String target_ssid_str = "";

static volatile uint32_t csi_frame_seq = 0;
static unsigned long lastTriggerUs = 0;
static unsigned long lastLocalRxMs = 0;
static unsigned long lastRemoteSendUs = 0;
static unsigned long lastStatusLogMs = 0;
static uint32_t remote_relayed_count = 0;
static int8_t last_remote_rssi = -50;
static const unsigned long triggerIntervalUs = 1000000UL / TRIGGER_RATE_HZ;
static const unsigned long minRemoteSendUs = 16666UL; // Max ~60 Hz relay over ESP-NOW

typedef struct __attribute__((packed)) {
  uint8_t  magic;       // 0xA5
  uint8_t  node_num;    // 2 = RX2
  uint32_t seq;
  int8_t   rssi;
  int8_t   noise_floor;
  uint8_t  channel;
  uint8_t  len;         // <= 128
  int8_t   buf[128];
} espnow_csi_pkt_t;

typedef struct {
  volatile bool ready;
  uint32_t seq;
  int8_t   rssi;
  int8_t   noise_floor;
  uint8_t  channel;
  uint16_t len;
  int8_t   buf[128];
} csi_mailbox_t;

static csi_mailbox_t local_mailbox = {false};
static csi_mailbox_t remote_rx2_mailbox = {false};

// Raw 802.11 Null Data Frame (24 bytes) -> Forces immediate 6M OFDM ACK from Router
uint8_t null_data_packet[24] = {
  0x48, 0x01,                         // Frame Control: Data Null (To DS)
  0x3a, 0x01,                         // Duration
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, // Addr 1: Router BSSID
  0x78, 0x1c, 0x3c, 0x2d, 0x2c, 0xd0, // Addr 2: RX1 MAC
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, // Addr 3: Router BSSID
  0x00, 0x00                          // Sequence Control
};

// Raw 802.11 Probe Request Frame -> Forces OFDM Probe Response from Router
uint8_t probe_req_packet[128];
size_t probe_req_len = 0;

void buildProbeRequestPacket(const String &ssid, const uint8_t *bssid, const uint8_t *src_mac) {
  uint8_t *p = probe_req_packet;
  *p++ = 0x40; *p++ = 0x00; // Probe Request
  *p++ = 0x00; *p++ = 0x00; // Duration
  memcpy(p, bssid, 6); p += 6;
  memcpy(p, src_mac, 6); p += 6;
  memcpy(p, bssid, 6); p += 6;
  *p++ = 0x00; *p++ = 0x00; // Seq

  uint8_t ssid_len = ssid.length();
  *p++ = 0x00;
  *p++ = ssid_len;
  if (ssid_len > 0) {
    memcpy(p, ssid.c_str(), ssid_len);
    p += ssid_len;
  }

  const uint8_t rates_ie[] = {0x01, 0x08, 0x8c, 0x12, 0x98, 0x24, 0xb0, 0x48, 0x60, 0x6c};
  memcpy(p, rates_ie, sizeof(rates_ie)); p += sizeof(rates_ie);

  const uint8_t ht_ie[] = {
    0x2d, 0x1a, 0x6e, 0x01, 0x03, 0xff, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00
  };
  memcpy(p, ht_ie, sizeof(ht_ie)); p += sizeof(ht_ie);

  probe_req_len = p - probe_req_packet;
}

void IRAM_ATTR wifi_csi_rx_callback(void *ctx, wifi_csi_info_t *info) {
  if (!info || !info->buf || info->len < 64) {
    return;
  }

  // Exclude peer ESP-NOW / trigger packets from contaminating Router->Node CSI
  if (is_gateway_rx1) {
    if (memcmp(info->mac, RX2_MAC, 6) == 0) {
      return;
    }
  } else {
    if (memcmp(info->mac, RX1_MAC, 6) == 0) {
      return;
    }
  }

  // Strict single-router filter: match Router BSSID (lower 5 bytes) or ACK addressed to RX1
  if (has_target_bssid) {
    bool match_router_mac = (memcmp(&info->mac[1], &target_bssid[1], 5) == 0);
    bool match_ack_to_rx1 = (memcmp(info->dmac, RX1_MAC, 6) == 0);
    if (!match_router_mac && !match_ack_to_rx1) {
      return;
    }
  }

  csi_frame_seq++;

  if (!local_mailbox.ready) {
    local_mailbox.seq = csi_frame_seq;
    local_mailbox.rssi = (int8_t)info->rx_ctrl.rssi;
    local_mailbox.noise_floor = (int8_t)info->rx_ctrl.noise_floor;
    local_mailbox.channel = (uint8_t)(info->rx_ctrl.channel > 0 ? info->rx_ctrl.channel : target_channel);
    uint16_t copy_len = (info->len <= 128) ? info->len : 128;
    local_mailbox.len = copy_len;
    memcpy((void *)local_mailbox.buf, info->buf, copy_len);
    local_mailbox.ready = true;
  }
}

void onEspNowRecv(const esp_now_recv_info_t *esp_now_info, const uint8_t *data, int data_len) {
  if (!data || data_len != (int)sizeof(espnow_csi_pkt_t)) {
    return;
  }
  const espnow_csi_pkt_t *pkt = (const espnow_csi_pkt_t *)data;
  if (pkt->magic != 0xA5 || pkt->len < 32 || pkt->len > 128) {
    return;
  }
  if (!remote_rx2_mailbox.ready) {
    remote_rx2_mailbox.seq = pkt->seq;
    remote_rx2_mailbox.rssi = pkt->rssi;
    remote_rx2_mailbox.noise_floor = pkt->noise_floor;
    remote_rx2_mailbox.channel = pkt->channel;
    remote_rx2_mailbox.len = pkt->len;
    memcpy((void *)remote_rx2_mailbox.buf, pkt->buf, pkt->len);
    remote_rx2_mailbox.ready = true;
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

    Serial.printf("  [%d] SSID: %-24s | BSSID: %02X:%02X:%02X:%02X:%02X:%02X | Ch: %2d | RSSI: %3d dBm\n",
      i, ssid.c_str(),
      bssid[0], bssid[1], bssid[2], bssid[3], bssid[4], bssid[5],
      ch, rssi
    );

    if (strlen(TARGET_SSID) > 0 && ssid == String(TARGET_SSID)) {
      bestIdx = i;
      break;
    }

    if (ssid.length() > 0 && rssi > bestRssi) {
      bestRssi = rssi;
      bestIdx = i;
    }
  }

  if (bestIdx < 0 && n > 0) {
    bestIdx = 0;
  }

  if (bestIdx >= 0) {
    target_ssid_str = WiFi.SSID(bestIdx);
    target_channel = WiFi.channel(bestIdx);
    memcpy(target_bssid, WiFi.BSSID(bestIdx), 6);
    has_target_bssid = true;

    memcpy(&null_data_packet[4], target_bssid, 6);
    memcpy(&null_data_packet[10], my_mac, 6);
    memcpy(&null_data_packet[16], target_bssid, 6);
    buildProbeRequestPacket(target_ssid_str, target_bssid, my_mac);

    Serial.printf(
      "[LOCKED] Target Router: '%s' | BSSID: %02X:%02X:%02X:%02X:%02X:%02X | Channel: %d | RSSI: %d dBm\n",
      target_ssid_str.c_str(),
      target_bssid[0], target_bssid[1], target_bssid[2],
      target_bssid[3], target_bssid[4], target_bssid[5],
      target_channel, WiFi.RSSI(bestIdx)
    );
  } else {
    Serial.println("[WARN] No router found in scan, defaulting to Channel 10.");
    target_channel = 10;
    has_target_bssid = false;
  }
}

void lockRadioAndCSI() {
  esp_wifi_set_ps(WIFI_PS_NONE);

  esp_wifi_set_promiscuous(true);
  wifi_promiscuous_filter_t filt;
  filt.filter_mask = WIFI_PROMIS_FILTER_MASK_ALL;
  esp_wifi_set_promiscuous_filter(&filt);

  wifi_promiscuous_filter_t ctrl_filt;
  ctrl_filt.filter_mask = WIFI_PROMIS_CTRL_FILTER_MASK_ALL;
  esp_wifi_set_promiscuous_ctrl_filter(&ctrl_filt);

  esp_wifi_set_channel(target_channel, WIFI_SECOND_CHAN_NONE);
  esp_wifi_set_bandwidth(WIFI_IF_STA, WIFI_BW_HT20);
  esp_wifi_config_80211_tx_rate(WIFI_IF_STA, WIFI_PHY_RATE_6M);

  wifi_csi_config_t csi_config = {0};
  csi_config.lltf_en           = true;
  csi_config.htltf_en          = true;
  csi_config.stbc_htltf2_en    = true;
  csi_config.ltf_merge_en      = true;
  csi_config.channel_filter_en = true;
  csi_config.manu_scale        = false;
  csi_config.shift             = 0;
  csi_config.dump_ack_en       = true;

  ESP_ERROR_CHECK(esp_wifi_set_csi(false));
  ESP_ERROR_CHECK(esp_wifi_set_csi_config(&csi_config));
  ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(wifi_csi_rx_callback, NULL));
  ESP_ERROR_CHECK(esp_wifi_set_csi(true));
}

void initEspNow() {
  ESP_ERROR_CHECK(esp_now_init());
  esp_now_peer_info_t peer = {0};
  peer.channel = 0; // Follow current primary channel
  peer.ifidx = WIFI_IF_STA;
  peer.encrypt = false;

  if (is_gateway_rx1) {
    ESP_ERROR_CHECK(esp_now_register_recv_cb(onEspNowRecv));
    memcpy(peer.peer_addr, RX2_MAC, 6);
    ESP_ERROR_CHECK(esp_now_add_peer(&peer));
    Serial.println("[ESPNOW] Ready as RX1 USB Gateway (listening for RX2).");
  } else {
    memcpy(peer.peer_addr, RX1_MAC, 6);
    ESP_ERROR_CHECK(esp_now_add_peer(&peer));
    Serial.println("[ESPNOW] Ready as RX2 Wireless Remote (relaying to RX1).");
  }
}

static char line_buf[1024];

void emitCsiLine(const char *tag, uint32_t seq, int8_t rssi, int8_t noise_floor, uint8_t ch, uint16_t len, const int8_t *buf) {
  int pos = snprintf(
    line_buf,
    sizeof(line_buf),
    "CSI_DATA,%s,%u,%02X:%02X:%02X:%02X:%02X:%02X,%d,11,0,0,0,0,0,0,0,0,0,%d,%u,0,0,0,0,0,%u,0,[",
    tag,
    seq,
    target_bssid[0], target_bssid[1], target_bssid[2],
    target_bssid[3], target_bssid[4], target_bssid[5],
    (int)rssi,
    (int)noise_floor,
    (unsigned int)ch,
    (unsigned int)len
  );

  for (int i = 0; i < (int)len && pos < (int)sizeof(line_buf) - 8; i++) {
    if (i > 0) line_buf[pos++] = ',';
    pos += snprintf(line_buf + pos, sizeof(line_buf) - pos, "%d", (int)buf[i]);
  }
  line_buf[pos++] = ']';
  line_buf[pos++] = '\r';
  line_buf[pos++] = '\n';
  Serial.write((const uint8_t *)line_buf, pos);
}

void setup() {
  Serial.setTxBufferSize(4096);
  Serial.begin(SERIAL_BAUD);
  delay(500);

  WiFi.mode(WIFI_STA);
  WiFi.disconnect();
  delay(200);

  esp_wifi_get_mac(WIFI_IF_STA, my_mac);
  is_gateway_rx1 = (memcmp(my_mac, RX1_MAC, 6) == 0);

  Serial.println("\n=======================================================");
  Serial.printf(
    "[RX] DRDO Wi-Fi Fencing Relay Node: %s (MAC %02X:%02X:%02X:%02X:%02X:%02X)\n",
    is_gateway_rx1 ? "RX1 (USB GATEWAY)" : "RX2 (WIRELESS REMOTE)",
    my_mac[0], my_mac[1], my_mac[2], my_mac[3], my_mac[4], my_mac[5]
  );
  Serial.println("=======================================================");

  selectTargetRouter();
  lockRadioAndCSI();
  initEspNow();

  lastLocalRxMs = millis();
  lastStatusLogMs = millis();
  Serial.printf("[RX] CSI Sniffing active on Channel %d @ %d baud.\n", target_channel, SERIAL_BAUD);
}

static uint16_t tx_seq_num = 0;

void loop() {
  unsigned long nowMs = millis();
  unsigned long nowUs = micros();

  if (is_gateway_rx1) {
    // 1. Output local RX1 CSI frame
    if (local_mailbox.ready) {
      lastLocalRxMs = nowMs;
      csi_mailbox_t copy = local_mailbox;
      local_mailbox.ready = false;
      emitCsiLine("RX1", copy.seq, copy.rssi, copy.noise_floor, copy.channel, copy.len, copy.buf);
    }

    // 2. Output remote RX2 CSI frame received over ESP-NOW
    if (remote_rx2_mailbox.ready) {
      csi_mailbox_t copy = remote_rx2_mailbox;
      remote_rx2_mailbox.ready = false;
      emitCsiLine("RX2", copy.seq, copy.rssi, copy.noise_floor, copy.channel, copy.len, copy.buf);
    }

    // 3. Inject 65 Hz 6 Mbps OFDM Null Data + Probe frames to elicit Router ACKs
    if (nowUs - lastTriggerUs >= triggerIntervalUs) {
      lastTriggerUs = nowUs;
      tx_seq_num++;
      if (has_target_bssid) {
        uint16_t seq_field = (tx_seq_num << 4);
        null_data_packet[22] = seq_field & 0xFF;
        null_data_packet[23] = (seq_field >> 8) & 0xFF;
        probe_req_packet[22] = seq_field & 0xFF;
        probe_req_packet[23] = (seq_field >> 8) & 0xFF;

        esp_wifi_80211_tx(WIFI_IF_STA, null_data_packet, sizeof(null_data_packet), false);
        if (tx_seq_num % 4 == 0 && probe_req_len >= 24) {
          esp_wifi_80211_tx(WIFI_IF_STA, probe_req_packet, probe_req_len, false);
        }
      }
    }

    // 4. 6-second Router-Loss Watchdog
    if (nowMs - lastLocalRxMs > 6000) {
      lastLocalRxMs = nowMs;
      Serial.println("[WATCHDOG][RX1] Router signal lost (>6s); rescanning 2.4 GHz...");
      esp_wifi_set_promiscuous(false);
      selectTargetRouter();
      lockRadioAndCSI();
    }
  } else {
    // RX2 Wireless Remote: relay captured Router->RX2 CSI over ESP-NOW to RX1
    if (local_mailbox.ready) {
      lastLocalRxMs = nowMs;
      if (nowUs - lastRemoteSendUs >= minRemoteSendUs) {
        lastRemoteSendUs = nowUs;
        espnow_csi_pkt_t pkt;
        pkt.magic = 0xA5;
        pkt.node_num = 2;
        pkt.seq = local_mailbox.seq;
        pkt.rssi = local_mailbox.rssi;
        pkt.noise_floor = local_mailbox.noise_floor;
        pkt.channel = local_mailbox.channel;
        pkt.len = (uint8_t)(local_mailbox.len <= 128 ? local_mailbox.len : 128);
        memcpy(pkt.buf, (const void *)local_mailbox.buf, pkt.len);
        local_mailbox.ready = false;

        last_remote_rssi = pkt.rssi;
        esp_now_send(RX1_MAC, (const uint8_t *)&pkt, sizeof(pkt));
        remote_relayed_count++;
      } else {
        local_mailbox.ready = false;
      }
    }

    // Periodic USB diagnostic heartbeat (ignored by CSIParser, helpful during flashing check)
    if (nowMs - lastStatusLogMs >= 2000) {
      lastStatusLogMs = nowMs;
      Serial.printf("[RX2] Relayed %u CSI frames -> RX1 | Last RSSI: %d dBm | Ch: %d\n",
        remote_relayed_count, (int)last_remote_rssi, target_channel);
    }

    // 15-second Router-Loss Watchdog for RX2
    if (nowMs - lastLocalRxMs > 15000) {
      lastLocalRxMs = nowMs;
      Serial.println("[WATCHDOG][RX2] Router signal lost (>15s); rescanning 2.4 GHz...");
      esp_wifi_set_promiscuous(false);
      selectTargetRouter();
      lockRadioAndCSI();
    }
  }
}
