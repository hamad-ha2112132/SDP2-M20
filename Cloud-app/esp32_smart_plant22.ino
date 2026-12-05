/*
 * ============================================================================
 *  Smart Plant Diagnostic System  —  ESP32  (WiFi + Arduino IoT Cloud + USB)
 * ============================================================================
 *   DHT11 DATA->GPIO4   RELAY IN->GPIO26   LCD SDA->21 SCL->22
 *   LDR node->GPIO34    SOIL AOUT->GPIO35
 * ============================================================================
 */

#include <ArduinoIoTCloud.h>
#include <Arduino_ConnectionHandler.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <DHT.h>

// ============================================================================
//  SECRETS  —  keep this sketch private.
// ============================================================================
const char DEVICE_LOGIN_NAME[] = "3efcaf4f-bc4c-4471-b652-b8fc2a58d5b6"; // Device ID
const char DEVICE_KEY[]        = "AsQbdsYhWHHJug8o4yvTmCew0";            // Secret Key
const char SSID[]              = "MW12VK_A2FD_2.4G";                                // WiFi name
const char PASS[]              = "10039893";                         // WiFi password

// ---------------- Pin configuration ----------------
#define DHT_PIN     4
#define DHT_TYPE    DHT11
#define RELAY_PIN   26
#define LDR_PIN     34
#define SOIL_PIN    35
#define I2C_SDA     21
#define I2C_SCL     22

// ---------------- Interaction thresholds ----------------
const float TEMP_HOT     = 30.0;   // above this -> fan ON + "Too hot for me!"
const float TEMP_COLD    = 15.0;   // at or below this -> "Too cold for me!"
const int   LIGHT_LOW    = 50;     // light % below this -> "Take me to sun!"
const int   SOIL_DRY_PCT = 30;     // soil % below this  -> "Water me!"

const bool  RELAY_ACTIVE_LOW = true;  // set false if your relay is active-HIGH

// ---------------- Sensor calibration (measured on this build) ----------------
const int SOIL_DRY_RAW    = 4095;   // dry  -> 0%
const int SOIL_WET_RAW    = 1800;   // wet  -> 100%
const int LIGHT_DARK_RAW  = 2150;   // dark   -> 0%
const int LIGHT_BRIGHT_RAW = 4095;  // bright -> 100%

// ---------------- Timing ----------------
const unsigned long SAMPLE_MS = 2000;
const unsigned long PAGE_MS   = 3000;

// ---------------- Cloud variables (names MUST match the Thing) ----------------
float  temperature;
int    humidity;
int    soil;
int    light;
String plantStatus;              // holds message + fan state

// ---------------- Objects & state ----------------
LiquidCrystal_I2C lcd(0x27, 16, 2);   // try 0x3F if the screen stays blank
DHT dht(DHT_PIN, DHT_TYPE);

bool fanOn = false;              // real fan state (relay) — not a cloud variable
bool cloudWasConnected = false;
unsigned long lastSample = 0;
unsigned long lastPage   = 0;
uint8_t page = 0;                      // 0 = temp/hum, 1 = soil, 2 = light

float gTemp = 0, gHum = 0;             // display copies for the LCD
int   gSoil = 0, gLight = 0;

// ---------------- Cloud property registration (5 properties) ----------------
void initProperties() {
  ArduinoCloud.setBoardId(DEVICE_LOGIN_NAME);
  ArduinoCloud.setSecretDeviceKey(DEVICE_KEY);
  ArduinoCloud.addProperty(temperature, READ, 10 * SECONDS, NULL);
  ArduinoCloud.addProperty(humidity,    READ, 10 * SECONDS, NULL);
  ArduinoCloud.addProperty(soil,        READ, 10 * SECONDS, NULL);
  ArduinoCloud.addProperty(light,       READ, 10 * SECONDS, NULL);
  ArduinoCloud.addProperty(plantStatus, READ, ON_CHANGE,    NULL);
}

WiFiConnectionHandler ArduinoIoTPreferredConnection(SSID, PASS);

// ---------------- Message logic ----------------
const char* tempMessage(float t) {
  if (t <= -99)       return "Temp sensor err";
  if (t >  TEMP_HOT)  return "Too hot for me!";
  if (t <= TEMP_COLD) return "Too cold for me!";
  return "Temp is good";
}
const char* soilMessage(int soilPct) {
  if (soilPct < SOIL_DRY_PCT) return "Water me!";
  return "Soil is good";
}
const char* lightMessage(int lightPct) {
  if (lightPct < LIGHT_LOW) return "Take me to sun!";
  return "Light is good";
}
const char* overallMessage(float t, int soilPct, int lightPct) {
  if (t > -99 && t >  TEMP_HOT)  return "Too hot for me!";
  if (t > -99 && t <= TEMP_COLD) return "Too cold for me!";
  if (soilPct < SOIL_DRY_PCT)    return "Water me!";
  if (lightPct < LIGHT_LOW)      return "Take me to sun!";
  return "I'm happy :)";
}

// ---------------- Helpers ----------------
void setRelay(bool on) {
  bool level = RELAY_ACTIVE_LOW ? !on : on;
  digitalWrite(RELAY_PIN, level ? HIGH : LOW);
}

int readAvg(int pin, int samples = 8) {
  long sum = 0;
  for (int i = 0; i < samples; i++) { sum += analogRead(pin); delayMicroseconds(200); }
  return (int)(sum / samples);
}

void drawLcd() {
  lcd.clear();
  if (page == 0) {                       // ---- Temp / Humidity ----
    lcd.setCursor(0, 0);
    if (gTemp <= -99) { lcd.print("T:--  H:--"); }
    else {
      lcd.print("T:"); lcd.print(gTemp, 1);
      lcd.print("C H:"); lcd.print((int)gHum); lcd.print("%");
    }
    lcd.setCursor(0, 1);
    lcd.print(tempMessage(gTemp));
  } else if (page == 1) {                // ---- Soil ----
    lcd.setCursor(0, 0);
    lcd.print("Soil: "); lcd.print(gSoil); lcd.print("%");
    lcd.setCursor(0, 1);
    lcd.print(soilMessage(gSoil));
  } else {                               // ---- Light ----
    lcd.setCursor(0, 0);
    lcd.print("Light: "); lcd.print(gLight); lcd.print("%");
    lcd.setCursor(0, 1);
    lcd.print(lightMessage(gLight));
  }
}

// ---------------- Setup ----------------
void setup() {
  Serial.begin(115200);
  delay(1000);

  pinMode(RELAY_PIN, OUTPUT);
  setRelay(false);
  analogReadResolution(12);
  dht.begin();

  Wire.begin(I2C_SDA, I2C_SCL);
  lcd.init();
  lcd.backlight();
  lcd.setCursor(0, 0); lcd.print("  Smart Plant  ");
  lcd.setCursor(0, 1); lcd.print(" Connecting... ");

  // ---- Arduino IoT Cloud ----
  initProperties();
  ArduinoCloud.begin(ArduinoIoTPreferredConnection);
  setDebugMessageLevel(4);   // 4 = verbose, for troubleshooting. Set back to 0
                             // once data is showing up in the cloud dashboard.
  ArduinoCloud.printDebugInfo();

  delay(1000);
  lcd.clear();
}

// ---------------- Main loop ----------------
void loop() {
  ArduinoCloud.update();     // keeps the cloud link alive (non-blocking)

  // one-time note on serial when the cloud link comes up or drops
  bool nowConnected = ArduinoCloud.connected();
  if (nowConnected != cloudWasConnected) {
    cloudWasConnected = nowConnected;
    Serial.println(nowConnected ? "// Arduino Cloud: connected"
                                : "// Arduino Cloud: disconnected");
  }

  unsigned long now = millis();

  if (now - lastSample >= SAMPLE_MS) {
    lastSample = now;

    float t = dht.readTemperature();
    float h = dht.readHumidity();
    if (isnan(t)) t = -99;
    if (isnan(h)) h = -1;

    int ldrRaw  = readAvg(LDR_PIN);
    int soilRaw = readAvg(SOIL_PIN);

    int lightPct = constrain(
        map(ldrRaw, LIGHT_DARK_RAW, LIGHT_BRIGHT_RAW, 0, 100), 0, 100);
    int soilPct  = constrain(
        map(soilRaw, SOIL_DRY_RAW, SOIL_WET_RAW, 0, 100), 0, 100);

    // Fan control: single threshold — above TEMP_HOT is ON, below is OFF
    if (t > -99) {
      fanOn = (t > TEMP_HOT);
      setRelay(fanOn);
    }

    // for the LCD (unchanged)
    gTemp = t; gHum = h; gSoil = soilPct; gLight = lightPct;

    // for Arduino Cloud (don't push the -99 / -1 error values for temp/hum)
    if (t > -99) temperature = t;
    if (h >= 0)  humidity    = (int)h;
    soil  = soilPct;
    light = lightPct;

    // plantStatus = plant message + fan state (so the fan shows online too)
    plantStatus = String(overallMessage(t, soilPct, lightPct))
                + " | Fan: " + (fanOn ? "ON" : "OFF");

    // for the desktop app — SAME JSON line as before, over USB serial
    String json = "{\"temp\":" + String(t, 1)
                + ",\"hum\":"   + String((int)h)
                + ",\"soil\":"  + String(soilPct)
                + ",\"light\":" + String(lightPct)
                + ",\"fan\":"   + String(fanOn ? 1 : 0)
                + ",\"msg\":\"" + String(overallMessage(t, soilPct, lightPct)) + "\"}";
    Serial.println(json);

    drawLcd();
  }

  if (now - lastPage >= PAGE_MS) {
    lastPage = now;
    page = (page + 1) % 3;
    drawLcd();
  }
}
