#include "SensorMesh.h"
#ifdef DS18B20_PIN
#include <OneWire.h>
#include <DallasTemperature.h>

OneWire oneWire(DS18B20_PIN);
DallasTemperature ds18b20(&oneWire);
static const uint32_t SENSOR_REPORT_INTERVAL_SECS = 60UL * 60UL;
#endif

#ifdef DISPLAY_CLASS
  #include "UITask.h"
  static UITask ui_task(display);
#endif

class MyMesh : public SensorMesh {
public:
  MyMesh(mesh::MainBoard& board, mesh::Radio& radio, mesh::MillisecondClock& ms, mesh::RNG& rng, mesh::RTCClock& rtc, mesh::MeshTables& tables)
     : SensorMesh(board, radio, ms, rng, rtc, tables),
       battery_data(12*24, 5*60)
#ifdef DS18B20_PIN
       , temp_data(12*24, 5*60)
#endif
  {
#ifdef DS18B20_PIN
    ds18b20.begin();
#endif
  }

#ifdef DS18B20_PIN
  bool shouldEnterDeepSleep() {
    if (!report_enqueued || hasPendingAlerts()) {
      return false;
    }
    alertIf(false, hourly_report, LOW_PRI_ALERT, "");
    return true;
  }
#endif

protected:
  /* ========================== custom logic here ========================== */
  Trigger low_batt, critical_batt;
  TimeSeriesData battery_data;
#ifdef DS18B20_PIN
  Trigger high_temp_alert, hourly_report;
  TimeSeriesData temp_data;
  float ds18b20_temperature = NAN;
  bool report_enqueued = false;
  bool recipient_warning_printed = false;
#endif

  void onSensorDataRead() override {
    float batt_voltage = getVoltage(TELEM_CHANNEL_SELF);
#ifdef DS18B20_PIN
    ds18b20.requestTemperatures();
    float tempC = ds18b20.getTempCByIndex(0);

    if (tempC != DEVICE_DISCONNECTED_C && tempC > -55.0f) {
      ds18b20_temperature = tempC;
      temp_data.recordData(getRTCClock(), tempC);
      alertIf(tempC > 30.0f, high_temp_alert, HIGH_PRI_ALERT, "High temperature warning");
    } else {
      alertIf(false, high_temp_alert, HIGH_PRI_ALERT, "");
    }

    if (!report_enqueued) {
      if (hasAlertRecipient(LOW_PRI_ALERT)) {
        char report[64];
        bool has_temperature = tempC != DEVICE_DISCONNECTED_C && tempC > -55.0f;
        bool has_battery_voltage = batt_voltage > 0.0f && batt_voltage <= 10.0f;
        if (has_temperature && has_battery_voltage) {
          snprintf(report, sizeof(report), "DS18B20: %.1f C; Battery: %.2f V",
                   tempC, batt_voltage);
        } else if (has_temperature) {
          snprintf(report, sizeof(report), "DS18B20: %.1f C", tempC);
        } else if (has_battery_voltage) {
          snprintf(report, sizeof(report), "DS18B20 sensor unavailable; Battery: %.2f V",
                   batt_voltage);
        } else {
          strcpy(report, "DS18B20 sensor unavailable");
        }
        alertIf(true, hourly_report, LOW_PRI_ALERT, report);
        report_enqueued = hourly_report.isTriggered();
      } else if (!recipient_warning_printed) {
        Serial.println("No alert-enabled ACL client; staying awake until one is configured.");
        recipient_warning_printed = true;
      }
    }
#endif

    battery_data.recordData(getRTCClock(), batt_voltage);   // record battery
    alertIf(batt_voltage < 3.4f, critical_batt, HIGH_PRI_ALERT, "Battery is critical!");
    alertIf(batt_voltage < 3.6f, low_batt, LOW_PRI_ALERT, "Battery is low");
  }

#ifdef DS18B20_PIN
  float getTelemetryTemperature() override {
    if (!isnan(ds18b20_temperature)) {
      return ds18b20_temperature;
    }
    return SensorMesh::getTelemetryTemperature();
  }

#endif

  int querySeriesData(uint32_t start_secs_ago, uint32_t end_secs_ago, MinMaxAvg dest[], int max_num) override {
    int count = 0;
    if (count < max_num) {
      battery_data.calcMinMaxAvg(getRTCClock(), start_secs_ago, end_secs_ago, &dest[count++], TELEM_CHANNEL_SELF, LPP_VOLTAGE);
    }
#ifdef DS18B20_PIN
    if (count < max_num) {
      temp_data.calcMinMaxAvg(getRTCClock(), start_secs_ago, end_secs_ago, &dest[count++], TELEM_CHANNEL_SELF, LPP_TEMPERATURE);
    }
#endif
    return count;
  }

  bool handleCustomCommand(uint32_t sender_timestamp, char* command, char* reply) override {
#ifdef DS18B20_PIN
    if (sender_timestamp == 0 && strcmp(command, "get ds18b20") == 0) {
      uint8_t device_count = ds18b20.getDeviceCount();
      if (device_count == 0) {
        snprintf(reply, 160, "No 1-Wire devices found on GPIO%d", DS18B20_PIN);
        return true;
      }

      DeviceAddress address;
      if (!ds18b20.getAddress(address, 0)) {
        snprintf(reply, 160, "Found %u 1-Wire device(s), but could not read ROM",
                 (unsigned)device_count);
        return true;
      }

      char address_hex[17];
      for (uint8_t i = 0; i < sizeof(address); i++) {
        snprintf(address_hex + i * 2, sizeof(address_hex) - i * 2, "%02X", address[i]);
      }

      ds18b20.requestTemperatures();
      float tempC = ds18b20.getTempC(address);
      if (tempC == DEVICE_DISCONNECTED_C) {
        snprintf(reply, 160, "1-Wire=%u ROM=%s read failed", (unsigned)device_count, address_hex);
      } else if (tempC < -55.0f || tempC > 125.0f) {
        snprintf(reply, 160, "1-Wire=%u ROM=%s invalid temp=%.1f C",
                 (unsigned)device_count, address_hex, tempC);
      } else {
        snprintf(reply, 160, "1-Wire=%u ROM=%s temp=%.1f C",
                 (unsigned)device_count, address_hex, tempC);
      }
      return true;
    }
#endif
    if (strcmp(command, "magic") == 0) {    // example 'custom' command handling
      strcpy(reply, "**Magic now done**");
      return true;   // handled
    }
    return false;  // not handled
  }
  /* ======================================================================= */
};

StdRNG fast_rng;
SimpleMeshTables tables;

MyMesh the_mesh(board, radio_driver, *new ArduinoMillis(), fast_rng, rtc_clock, tables);

void halt() {
  while (1) ;
}

static char command[160];

void setup() {
  Serial.begin(115200);
  delay(1000);

  board.begin();

#ifdef HAS_EXTERNAL_WATCHDOG
  external_watchdog.begin();
#endif

#ifdef DISPLAY_CLASS
  if (display.begin()) {
    display.startFrame();
    display.print("Please wait...");
    display.endFrame();
  }
#endif

  if (!radio_init()) { halt(); }

  fast_rng.begin(radio_driver.getRngSeed());

  FILESYSTEM* fs;
#if defined(NRF52_PLATFORM) || defined(STM32_PLATFORM)
  InternalFS.begin();
  fs = &InternalFS;
  IdentityStore store(InternalFS, "");
#elif defined(ESP32)
  SPIFFS.begin(true);
  fs = &SPIFFS;
  IdentityStore store(SPIFFS, "/identity");
#elif defined(RP2040_PLATFORM)
  LittleFS.begin();
  fs = &LittleFS;
  IdentityStore store(LittleFS, "/identity");
  store.begin();
#else
  #error "need to define filesystem"
#endif
  if (!store.load("_main", the_mesh.self_id)) {
    MESH_DEBUG_PRINTLN("Generating new keypair");
    the_mesh.self_id = radio_new_identity();   // create new random identity
    int count = 0;
    while (count < 10 && (the_mesh.self_id.pub_key[0] == 0x00 || the_mesh.self_id.pub_key[0] == 0xFF)) {  // reserved id hashes
      the_mesh.self_id = radio_new_identity(); count++;
    }
    store.save("_main", the_mesh.self_id);
  }

  Serial.print("Sensor ID: ");
  mesh::Utils::printHex(Serial, the_mesh.self_id.pub_key, PUB_KEY_SIZE); Serial.println();

  command[0] = 0;

  sensors.begin();

  the_mesh.begin(fs);

#ifdef DISPLAY_CLASS
  ui_task.begin(the_mesh.getNodePrefs(), FIRMWARE_BUILD_DATE, FIRMWARE_VERSION);
#endif

  // send out initial zero hop Advertisement to the mesh
#if ENABLE_ADVERT_ON_BOOT == 1
  the_mesh.sendSelfAdvertisement(16000, false);
#endif
}

void loop() {
  int len = strlen(command);
  // `command` must stay NUL-terminated within its bounds. If it ever isn't,
  // strlen() above can return >= sizeof(command) and the loop below would then
  // index past the buffer, so clamp defensively.
  if (len >= (int)sizeof(command)) {
    command[0] = 0;
    len = 0;
  }
  while (Serial.available() && len < sizeof(command)-1) {
    char c = Serial.read();
    if (c != '\n') {
      command[len++] = c;
      command[len] = 0;
    }
    Serial.print(c);
  }
  if (len == sizeof(command)-1) {  // buffer full: treat as a completed line
    command[sizeof(command)-2] = '\r';  // place end-of-line marker inside the buffer
    command[sizeof(command)-1] = 0;     // keep the buffer NUL-terminated
  }

  if (len > 0 && command[len - 1] == '\r') {  // received complete line
    command[len - 1] = 0;  // replace newline with C string null terminator
    char reply[160];
    the_mesh.handleCommand(NULL, 0, command, reply);  // NOTE: there is no sender_timestamp via serial!
    if (reply[0]) {
      Serial.print("  -> "); Serial.println(reply);
    }

    command[0] = 0;  // reset command buffer
  }

  board.loop();   // let the board feed its watchdog, run periodic housekeeping

  the_mesh.loop();
  sensors.loop();
#ifdef DISPLAY_CLASS
  ui_task.loop();
#endif
  rtc_clock.tick();
#ifdef HAS_EXTERNAL_WATCHDOG
  external_watchdog.loop();
#endif
#ifdef DS18B20_PIN
  if (the_mesh.shouldEnterDeepSleep()) {
    Serial.println("Hourly report attempt finished; entering deep sleep.");
    board.enterDeepSleep(SENSOR_REPORT_INTERVAL_SECS);
  }
#endif
}
