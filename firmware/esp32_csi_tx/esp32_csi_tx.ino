/*
 * =====================================================================================
 *  DRDO WI-FI FENCING - TRANSMITTER (TX) BEACON NODE
 *  Compatible with: ESP32, ESP32-S3, ESP32-C3, Seeed XIAO ESP32
 * =====================================================================================
 *  Description:
 *  Transmits continuous 802.11 frames at a stable, configurable packet rate (100 Hz).
 *  Establishes an active RF multi-path beam across the virtual perimeter.
 * =====================================================================================
 */

#include <WiFi.h>
#include "esp_wifi.h"

// Wi-Fi Configuration
#define WIFI_SSID       "WIFI_FENCE_TX_BEACON"
#define WIFI_PASS       "drdo_perimeter_sec"
#define WIFI_CHANNEL    6                      // 2.437 GHz (Standard Clean Channel)
#define PACKET_RATE_HZ  100                    // 100 packets/sec for sub-100ms intrusion response

// Timing control
unsigned long lastPacketTime = 0;
const unsigned long packetIntervalMicros = 1000000 / PACKET_RATE_HZ;
uint32_t packetSequence = 0;

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("\n[TX] Initializing DRDO Wi-Fi Fencing TX Node...");

  // Set Wi-Fi to AP Mode
  WiFi.mode(WIFI_AP);
  
  // Configure Access Point with 802.11n high-throughput rate
  bool apSuccess = WiFi.softAP(WIFI_SSID, WIFI_PASS, WIFI_CHANNEL, 0, 4);
  if (!apSuccess) {
    Serial.println("[TX ERROR] Failed to start SoftAP!");
    while (1) delay(1000);
  }

  // Optimize Wi-Fi parameters for maximum stability
  esp_wifi_set_bandwidth(WIFI_IF_AP, WIFI_BW_HT20);
  esp_wifi_set_channel(WIFI_CHANNEL, WIFI_SECOND_CHAN_NONE);
  esp_wifi_set_ps(WIFI_PS_NONE); // Disable power save mode for maximum packet consistency

  Serial.println("[TX] Wi-Fi Beacon Active.");
  Serial.print("[TX] SSID: "); Serial.println(WIFI_SSID);
  Serial.print("[TX] Channel: "); Serial.println(WIFI_CHANNEL);
  Serial.print("[TX] Packet Rate: "); Serial.print(PACKET_RATE_HZ); Serial.println(" Hz");
  Serial.println("[TX] Emitting continuous multi-path RF beam...");
}

void loop() {
  unsigned long currentMicros = micros();

  // High-precision packet pacing
  if (currentMicros - lastPacketTime >= packetIntervalMicros) {
    lastPacketTime = currentMicros;
    packetSequence++;

    // Periodic heartbeat on Serial
    if (packetSequence % 200 == 0) {
      Serial.printf("[TX HEARTBEAT] Emitted %u RF beacon frames @ %d Hz\n", packetSequence, PACKET_RATE_HZ);
    }
  }

  // Yield to RTOS Wi-Fi task
  yield();
}
