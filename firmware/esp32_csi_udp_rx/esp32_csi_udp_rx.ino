/*
 * =====================================================================================
 *  DRDO WI-FI FENCING - WIRELESS MULTI-NODE UDP CSI RECEIVER (RX1 / RX2)
 *  Compatible with: ESP32, ESP32-S3, ESP32-C3, Seeed XIAO ESP32
 * =====================================================================================
 *  Architecture:
 *  1. Connects in Station mode to the standalone Router (no internet required).
 *  2. Auto-discovers the Laptop backend on the same local Wi-Fi via UDP HELLO/ACK_HOST
 *     handshake on port 5555 (zero hardcoded laptop IPs).
 *  3. Triggers continuous 6 Mbps OFDM Router ACKs via lightweight gateway UDP pings
 *     and captures strict single-router CSI (64 subcarriers).
 *  4. Streams tagged JSON CSI frames {"node_id": NODE_ID, ...} over unicast UDP.
 * =====================================================================================
 */

#include <Arduino.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include "esp_wifi.h"

#ifndef NODE_ID
#define NODE_ID "RX1"
#endif

#ifndef ROUTER_SSID
#define ROUTER_SSID "Udgatalabguest"
#endif

#ifndef ROUTER_PASS
#define ROUTER_PASS ""
#endif

#ifndef UDP_PORT
#define UDP_PORT 5555
#endif

#define SERIAL_BAUD     115200
#define TRIGGER_RATE_HZ 65

static WiFiUDP udp;
static volatile uint32_t csi_frame_seq = 0;
static uint8_t ap_bssid[6] = {0};
static uint8_t my_mac[6] = {0};
static bool has_ap_bssid = false;
static int locked_channel = 1;

static IPAddress laptop_ip;
static bool has_laptop = false;
static unsigned long lastHostAckMs = 0;
static unsigned long lastHelloMs = 0;
static unsigned long lastTriggerUs = 0;
static unsigned long lastTxUs = 0;
static const unsigned long triggerIntervalUs = 1000000UL / TRIGGER_RATE_HZ;
static const unsigned long minTxIntervalUs = 13333UL; // Cap ~75 Hz per node

typedef struct {
  volatile bool ready;
  uint32_t seq;
  uint8_t mac[6];
  wifi_pkt_rx_ctrl_t rx_ctrl;
  uint16_t len;
  int8_t buf[128];
} csi_mailbox_t;

static csi_mailbox_t csi_mailbox = {false};

void IRAM_ATTR wifi_csi_rx_callback(void *ctx, wifi_csi_info_t *info) {
  if (!info || !info->buf || info->len < 64) {
    return;
  }

  // Strict single-router filter: match Router BSSID (lower 5 bytes) or ACK addressed to my_mac
  bool match_router_mac = true;
  if (has_ap_bssid) {
    match_router_mac = (memcmp(&info->mac[1], &ap_bssid[1], 5) == 0);
    bool match_ack_to_us = (memcmp(info->dmac, my_mac, 6) == 0);
    if (!match_router_mac && !match_ack_to_us) {
      return;
    }
  }

  csi_frame_seq++;

  if (!csi_mailbox.ready) {
    csi_mailbox.seq = csi_frame_seq;
    if (has_ap_bssid && !match_router_mac) {
      memcpy((void *)csi_mailbox.mac, ap_bssid, 6);
    } else {
      memcpy((void *)csi_mailbox.mac, info->mac, 6);
    }
    csi_mailbox.rx_ctrl = info->rx_ctrl;
    uint16_t copy_len = (info->len <= 128) ? info->len : 128;
    csi_mailbox.len = copy_len;
    memcpy((void *)csi_mailbox.buf, info->buf, copy_len);
    csi_mailbox.ready = true;
  }
}

void connectToRouter() {
  WiFi.mode(WIFI_STA);
  WiFi.disconnect(false);
  delay(150);

  Serial.printf("[WIFI][%s] Connecting to SSID '%s'...\n", NODE_ID, ROUTER_SSID);
  if (strlen(ROUTER_PASS) > 0) {
    WiFi.begin(ROUTER_SSID, ROUTER_PASS);
  } else {
    WiFi.begin(ROUTER_SSID);
  }

  unsigned long startWait = millis();
  while (WiFi.status() != WL_CONNECTED) {
    delay(250);
    Serial.print(".");
    if (millis() - startWait > 15000) {
      Serial.println("\n[WIFI] Retry connection...");
      WiFi.disconnect(false);
      delay(200);
      if (strlen(ROUTER_PASS) > 0) {
        WiFi.begin(ROUTER_SSID, ROUTER_PASS);
      } else {
        WiFi.begin(ROUTER_SSID);
      }
      startWait = millis();
    }
  }
  Serial.println();

  esp_wifi_get_mac(WIFI_IF_STA, my_mac);
  uint8_t *bssid = WiFi.BSSID();
  if (bssid) {
    memcpy(ap_bssid, bssid, 6);
    has_ap_bssid = true;
  }
  locked_channel = WiFi.channel();
  esp_wifi_set_ps(WIFI_PS_NONE);

  Serial.printf(
    "[LOCKED][%s] IP: %s | GW: %s | Ch: %d | BSSID: %02X:%02X:%02X:%02X:%02X:%02X | RSSI: %d dBm\n",
    NODE_ID,
    WiFi.localIP().toString().c_str(),
    WiFi.gatewayIP().toString().c_str(),
    locked_channel,
    ap_bssid[0], ap_bssid[1], ap_bssid[2], ap_bssid[3], ap_bssid[4], ap_bssid[5],
    WiFi.RSSI()
  );
}

void configureCSI() {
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

void sendHelloBroadcast() {
  IPAddress local = WiFi.localIP();
  IPAddress mask = WiFi.subnetMask();
  IPAddress bcast(
    (local[0] & mask[0]) | (~mask[0] & 0xFF),
    (local[1] & mask[1]) | (~mask[1] & 0xFF),
    (local[2] & mask[2]) | (~mask[2] & 0xFF),
    (local[3] & mask[3]) | (~mask[3] & 0xFF)
  );

  char hello_msg[48];
  snprintf(hello_msg, sizeof(hello_msg), "HELLO:%s", NODE_ID);
  udp.beginPacket(bcast, UDP_PORT);
  udp.write((const uint8_t *)hello_msg, strlen(hello_msg));
  udp.endPacket();
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  delay(400);
  Serial.println("\n=======================================================");
  Serial.printf("[RX] DRDO Wi-Fi Fencing Wireless UDP Node: %s\n", NODE_ID);
  Serial.println("=======================================================");

  connectToRouter();
  udp.begin(UDP_PORT);
  configureCSI();
  sendHelloBroadcast();
  lastHelloMs = millis();
  Serial.printf("[UDP][%s] Discovery active on port %d.\n", NODE_ID, UDP_PORT);
}

static char json_buf[768];

void loop() {
  // 1. Auto-reconnect if Wi-Fi drops
  if (WiFi.status() != WL_CONNECTED) {
    has_ap_bssid = false;
    connectToRouter();
    udp.begin(UDP_PORT);
    configureCSI();
    lastHelloMs = 0;
    return;
  }

  unsigned long nowMs = millis();
  unsigned long nowUs = micros();

  // 2. Listen for ACK_HOST from Laptop backend
  int pktSize = udp.parsePacket();
  if (pktSize > 0) {
    char rx_buf[64];
    int len = udp.read(rx_buf, min(pktSize, (int)sizeof(rx_buf) - 1));
    if (len > 0) {
      rx_buf[len] = '\0';
      if (strstr(rx_buf, "ACK_HOST") != nullptr) {
        if (!has_laptop || laptop_ip != udp.remoteIP()) {
          laptop_ip = udp.remoteIP();
          Serial.printf("[HOST][%s] Discovered Laptop backend at %s:%d\n", NODE_ID, laptop_ip.toString().c_str(), UDP_PORT);
        }
        has_laptop = true;
        lastHostAckMs = nowMs;
      }
    }
  }

  // 3. Broadcast HELLO until discovered (or if host ACK timed out > 8s)
  if (!has_laptop || (nowMs - lastHostAckMs > 8000)) {
    if (nowMs - lastHelloMs >= 500) {
      lastHelloMs = nowMs;
      sendHelloBroadcast();
    }
  }

  // 4. Trigger continuous OFDM Router ACKs (~65 Hz) via lightweight gateway UDP ping
  if (nowUs - lastTriggerUs >= triggerIntervalUs) {
    lastTriggerUs = nowUs;
    uint8_t ping_byte = 0x55;
    udp.beginPacket(WiFi.gatewayIP(), 9);
    udp.write(&ping_byte, 1);
    udp.endPacket();
  }

  // 5. Stream captured CSI to discovered Laptop over unicast UDP
  if (csi_mailbox.ready) {
    if (has_laptop && (nowUs - lastTxUs >= minTxIntervalUs)) {
      lastTxUs = nowUs;
      wifi_pkt_rx_ctrl_t rx_ctrl = csi_mailbox.rx_ctrl;
      uint16_t len = csi_mailbox.len;
      uint32_t seq = csi_mailbox.seq;
      uint8_t mac_copy[6];
      memcpy(mac_copy, (const void *)csi_mailbox.mac, 6);
      int8_t local_csi[128];
      memcpy(local_csi, (const void *)csi_mailbox.buf, len);
      csi_mailbox.ready = false;

      int ch = rx_ctrl.channel > 0 ? rx_ctrl.channel : locked_channel;
      int pos = snprintf(
        json_buf,
        sizeof(json_buf),
        "{\"node_id\":\"%s\",\"seq\":%u,\"rssi\":%d,\"noise\":%d,\"channel\":%d,\"mac\":\"%02X:%02X:%02X:%02X:%02X:%02X\",\"esp32_iq\":1,\"csi\":[",
        NODE_ID,
        seq,
        (int)rx_ctrl.rssi,
        (int)rx_ctrl.noise_floor,
        ch,
        mac_copy[0], mac_copy[1], mac_copy[2], mac_copy[3], mac_copy[4], mac_copy[5]
      );

      for (int i = 0; i < len && pos < (int)sizeof(json_buf) - 10; i++) {
        if (i > 0) json_buf[pos++] = ',';
        pos += snprintf(json_buf + pos, sizeof(json_buf) - pos, "%d", (int)local_csi[i]);
      }
      pos += snprintf(json_buf + pos, sizeof(json_buf) - pos, "]}");

      udp.beginPacket(laptop_ip, UDP_PORT);
      udp.write((const uint8_t *)json_buf, pos);
      udp.endPacket();
    } else if (!has_laptop) {
      csi_mailbox.ready = false;
    }
  }
}
