#include "SensorMesh.h"
#ifdef DS18B20_PIN
#include <OneWire.h>
#include <DallasTemperature.h>
#include <ctype.h>

#define MAX_DS18B20_PROBES 3
#define DS18B20_ROM_TEXT_LEN 17
#define DS18B20_PROBE_NAME_LEN 13

OneWire oneWire(DS18B20_PIN);
DallasTemperature ds18b20(&oneWire);
static const uint32_t SENSOR_REPORT_INTERVAL_SECS = 60UL * 60UL;
static const uint32_t SENSOR_CLI_WINDOW_MILLIS = 60UL * 1000UL;

struct ProbeName {
  char rom[DS18B20_ROM_TEXT_LEN];
  char name[DS18B20_PROBE_NAME_LEN];
};

struct ProbeReading {
  char rom[DS18B20_ROM_TEXT_LEN];
  char name[DS18B20_PROBE_NAME_LEN];
  float temperature;
  bool available;
};

static File openProbeNamesForWrite(FILESYSTEM* fs) {
#if defined(NRF52_PLATFORM) || defined(STM32_PLATFORM)
  fs->remove("/ds18b20.names");
  return fs->open("/ds18b20.names", FILE_O_WRITE);
#elif defined(RP2040_PLATFORM)
  return fs->open("/ds18b20.names", "w");
#else
  return fs->open("/ds18b20.names", "w", true);
#endif
}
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
       memset(probe_names, 0, sizeof(probe_names));
#endif
  }

#ifdef DS18B20_PIN
  void begin(FILESYSTEM* fs) {
       _fs = fs;
       loadProbeNames();
       SensorMesh::begin(fs);
       cli_window_started_at = millis();
  }
#endif

#ifdef DS18B20_PIN
  bool shouldEnterDeepSleep() {
    if ((uint32_t)(millis() - cli_window_started_at) <
        SENSOR_CLI_WINDOW_MILLIS) {
      return false;
    }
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
  uint32_t cli_window_started_at = 0;
  FILESYSTEM* _fs = nullptr;
  ProbeName probe_names[MAX_DS18B20_PROBES];
#endif

  void onSensorDataRead() override {
    float batt_voltage = getVoltage(TELEM_CHANNEL_SELF);
#ifdef DS18B20_PIN
    ProbeReading readings[MAX_DS18B20_PROBES];
    uint8_t reading_count = sampleProbes(readings);
    bool has_valid_temperature = false;
    bool has_high_temperature = false;
    char high_temperature_text[64] = "High temperature warning";

    for (uint8_t i = 0; i < reading_count; i++) {
      if (!readings[i].available) {
        continue;
      }
      if (!has_valid_temperature) {
        ds18b20_temperature = readings[i].temperature;
        has_valid_temperature = true;
        temp_data.recordData(getRTCClock(), readings[i].temperature);
      }
      if (readings[i].temperature > 30.0f && !has_high_temperature) {
        snprintf(high_temperature_text, sizeof(high_temperature_text),
                 "High temperature: %s %.1f C", readings[i].name,
                 readings[i].temperature);
        has_high_temperature = true;
      }
    }

    if (!has_valid_temperature) {
      ds18b20_temperature = NAN;
    }
    alertIf(has_high_temperature, high_temp_alert, HIGH_PRI_ALERT,
            high_temperature_text);

    if (!report_enqueued) {
      if (hasAlertRecipient(LOW_PRI_ALERT)) {
        char report[160];
        bool has_battery_voltage = batt_voltage > 0.0f && batt_voltage <= 10.0f;
        size_t used = (size_t)snprintf(report, sizeof(report), "DS18B20: ");
        for (uint8_t i = 0; i < reading_count && used < sizeof(report); i++) {
          int written = snprintf(
              report + used, sizeof(report) - used, "%s%s=%s",
              i == 0 ? "" : ", ", readings[i].name,
              readings[i].available ? "" : "unavailable");
          if (written < 0 || (size_t)written >= sizeof(report) - used) {
            used = sizeof(report);
            break;
          }
          used += (size_t)written;
          if (readings[i].available && used < sizeof(report)) {
            written = snprintf(report + used, sizeof(report) - used, "%.1f C",
                               readings[i].temperature);
            if (written < 0 || (size_t)written >= sizeof(report) - used) {
              used = sizeof(report);
              break;
            }
            used += (size_t)written;
          }
        }
        if (has_battery_voltage && used < sizeof(report)) {
          snprintf(report + used, sizeof(report) - used, "; Battery: %.2f V",
                   batt_voltage);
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
    if (sender_timestamp == 0 &&
        (strcmp(command, "get ds18b20") == 0 ||
         strcmp(command, "scan ds18b20") == 0)) {
      ds18b20.begin();
      uint8_t device_count = ds18b20.getDeviceCount();
      if (device_count == 0) {
        snprintf(reply, 160, "No 1-Wire devices found on GPIO%d", DS18B20_PIN);
        return true;
      }

      ds18b20.requestTemperatures();
      size_t used = (size_t)snprintf(reply, 160, "1-Wire=%u", (unsigned)device_count);
      uint8_t shown = device_count < MAX_DS18B20_PROBES
                          ? device_count
                          : MAX_DS18B20_PROBES;
      for (uint8_t i = 0; i < shown && used < 160; i++) {
        DeviceAddress address;
        char address_hex[DS18B20_ROM_TEXT_LEN];
        if (!ds18b20.getAddress(address, i)) {
          int written = snprintf(reply + used, 160 - used, "; probe%u=ROM_ERROR",
                                 (unsigned)i + 1);
          if (written > 0 && (size_t)written < 160 - used) {
            used += (size_t)written;
          }
          continue;
        }
        formatRom(address, address_hex);
        float tempC = ds18b20.getTempC(address);
        int written;
        if (tempC == DEVICE_DISCONNECTED_C || tempC < -55.0f || tempC > 125.0f) {
          written = snprintf(reply + used, 160 - used, "; %s=ERR", address_hex);
        } else {
          written = snprintf(reply + used, 160 - used, "; %s=%.1fC", address_hex, tempC);
        }
        if (written > 0 && (size_t)written < 160 - used) {
          used += (size_t)written;
        }
      }
      return true;
    }

    if (sender_timestamp == 0 && strcmp(command, "get ds18b20 names") == 0) {
      formatProbeNames(reply);
      return true;
    }

    if (sender_timestamp == 0 && strncmp(command, "set ds18b20 ", 12) == 0) {
      char* rom = command + 12;
      char* name = strchr(rom, ' ');
      if (name == nullptr) {
        strcpy(reply, "Use: set ds18b20 <ROM> <name>");
        return true;
      }
      *name++ = 0;
      while (*name == ' ') name++;
      if (!validRom(rom) || !validProbeName(name)) {
        strcpy(reply, "ROM must be 16 hex; name: 1-12 letters/digits/_/-");
        return true;
      }
      if (!setProbeName(rom, name)) {
        strcpy(reply, "Name already used or 3 probe names configured");
        return true;
      }
      strcpy(reply, saveProbeNames() ? "OK" : "Could not save probe names");
      return true;
    }

    if (sender_timestamp == 0 && strncmp(command, "clear ds18b20 ", 14) == 0) {
      const char* rom = command + 14;
      if (!validRom(rom)) {
        strcpy(reply, "Use: clear ds18b20 <ROM>");
        return true;
      }
      if (!clearProbeName(rom)) {
        strcpy(reply, "No name configured for that ROM");
        return true;
      }
      strcpy(reply, saveProbeNames() ? "OK" : "Could not save probe names");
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

#ifdef DS18B20_PIN
private:
  void loadProbeNames() {
    memset(probe_names, 0, sizeof(probe_names));
    if (_fs == nullptr || !_fs->exists("/ds18b20.names")) {
      return;
    }
#if defined(RP2040_PLATFORM)
    File file = _fs->open("/ds18b20.names", "r");
#else
    File file = _fs->open("/ds18b20.names");
#endif
    if (!file) {
      return;
    }
    bool valid = file.read((uint8_t*)probe_names, sizeof(probe_names)) ==
                 sizeof(probe_names);
    file.close();
    for (uint8_t i = 0; valid && i < MAX_DS18B20_PROBES; i++) {
      if (probe_names[i].rom[0] != 0 &&
          (!validRom(probe_names[i].rom) ||
           !validProbeName(probe_names[i].name))) {
        valid = false;
      }
    }
    if (!valid) {
      memset(probe_names, 0, sizeof(probe_names));
      Serial.println("Invalid DS18B20 name file; names reset.");
    }
  }

  bool saveProbeNames() {
    if (_fs == nullptr) {
      return false;
    }
    File file = openProbeNamesForWrite(_fs);
    if (!file) {
      return false;
    }
    bool success = file.write((uint8_t*)probe_names, sizeof(probe_names)) ==
                   sizeof(probe_names);
    file.close();
    return success;
  }

  static void formatRom(const DeviceAddress address, char* dest) {
    for (uint8_t i = 0; i < 8; i++) {
      snprintf(dest + i * 2, DS18B20_ROM_TEXT_LEN - i * 2, "%02X", address[i]);
    }
  }

  static bool validRom(const char* rom) {
    uint8_t len = 0;
    while (len < DS18B20_ROM_TEXT_LEN && rom[len] != 0) {
      len++;
    }
    if (len != 16) {
      return false;
    }
    for (uint8_t i = 0; i < 16; i++) {
      if (!isxdigit((unsigned char)rom[i])) {
        return false;
      }
    }
    return true;
  }

  static bool validProbeName(const char* name) {
    size_t len = 0;
    while (len < DS18B20_PROBE_NAME_LEN && name[len] != 0) {
      len++;
    }
    if (len == 0 || len >= DS18B20_PROBE_NAME_LEN) {
      return false;
    }
    for (size_t i = 0; i < len; i++) {
      char c = name[i];
      if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
            (c >= '0' && c <= '9') || c == '_' || c == '-')) {
        return false;
      }
    }
    return true;
  }

  static bool romMatches(const char* left, const char* right) {
    for (uint8_t i = 0; i < DS18B20_ROM_TEXT_LEN - 1; i++) {
      if (toupper((unsigned char)left[i]) !=
          toupper((unsigned char)right[i])) {
        return false;
      }
    }
    return true;
  }

  void formatProbeNames(char* reply) const {
    size_t used = 0;
    for (uint8_t i = 0; i < MAX_DS18B20_PROBES; i++) {
      const ProbeName& entry = probe_names[i];
      if (entry.rom[0] == 0) {
        continue;
      }
      int written = snprintf(reply + used, 160 - used, "%s%s=%s",
                             used == 0 ? "" : "; ", entry.rom, entry.name);
      if (written < 0 || (size_t)written >= 160 - used) {
        break;
      }
      used += (size_t)written;
    }
    if (used == 0) {
      strcpy(reply, "No DS18B20 names configured");
    }
  }

  bool setProbeName(const char* rom, const char* name) {
    int slot = -1;
    for (uint8_t i = 0; i < MAX_DS18B20_PROBES; i++) {
      if (probe_names[i].rom[0] == 0 && slot < 0) {
        slot = i;
      } else if (romMatches(probe_names[i].rom, rom)) {
        slot = i;
      } else if (probe_names[i].name[0] != 0 &&
                 strcmp(probe_names[i].name, name) == 0) {
        return false;
      }
    }
    if (slot < 0) {
      return false;
    }
    for (uint8_t i = 0; i < 16; i++) {
      probe_names[slot].rom[i] = toupper((unsigned char)rom[i]);
    }
    probe_names[slot].rom[16] = 0;
    StrHelper::strncpy(probe_names[slot].name, name,
                       sizeof(probe_names[slot].name));
    return true;
  }

  bool clearProbeName(const char* rom) {
    for (uint8_t i = 0; i < MAX_DS18B20_PROBES; i++) {
      if (probe_names[i].rom[0] != 0 && romMatches(probe_names[i].rom, rom)) {
        memset(&probe_names[i], 0, sizeof(probe_names[i]));
        return true;
      }
    }
    return false;
  }

  const char* getProbeName(const char* rom, uint8_t index) const {
    for (uint8_t i = 0; i < MAX_DS18B20_PROBES; i++) {
      if (probe_names[i].rom[0] != 0 && romMatches(probe_names[i].rom, rom)) {
        return probe_names[i].name;
      }
    }
    static char default_name[DS18B20_PROBE_NAME_LEN];
    snprintf(default_name, sizeof(default_name), "probe%u", (unsigned)index + 1);
    return default_name;
  }

  uint8_t sampleProbes(ProbeReading* readings) {
    memset(readings, 0, sizeof(ProbeReading) * MAX_DS18B20_PROBES);
    ds18b20.begin();
    uint8_t device_count = ds18b20.getDeviceCount();
    ds18b20.requestTemperatures();
    uint8_t count = 0;
    uint8_t found_count = device_count < MAX_DS18B20_PROBES
                              ? device_count
                              : MAX_DS18B20_PROBES;
    for (uint8_t i = 0; i < found_count; i++) {
      DeviceAddress address;
      if (!ds18b20.getAddress(address, i)) {
        continue;
      }
      ProbeReading& reading = readings[count++];
      formatRom(address, reading.rom);
      StrHelper::strncpy(reading.name, getProbeName(reading.rom, i),
                         sizeof(reading.name));
      reading.temperature = ds18b20.getTempC(address);
      reading.available = reading.temperature != DEVICE_DISCONNECTED_C &&
                          reading.temperature >= -55.0f &&
                          reading.temperature <= 125.0f;
    }

    for (uint8_t i = 0; i < MAX_DS18B20_PROBES && count < MAX_DS18B20_PROBES; i++) {
      const ProbeName& configured = probe_names[i];
      if (configured.rom[0] == 0) {
        continue;
      }
      bool found = false;
      for (uint8_t j = 0; j < count; j++) {
        if (romMatches(readings[j].rom, configured.rom)) {
          found = true;
          break;
        }
      }
      if (!found) {
        ProbeReading& reading = readings[count++];
        StrHelper::strncpy(reading.rom, configured.rom, sizeof(reading.rom));
        StrHelper::strncpy(reading.name, configured.name, sizeof(reading.name));
        reading.temperature = NAN;
        reading.available = false;
      }
    }
    if (count == 0) {
      StrHelper::strncpy(readings[0].name, "probe1", sizeof(readings[0].name));
      readings[0].temperature = NAN;
      readings[0].available = false;
      count = 1;
    }
    return count;
  }
#endif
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
