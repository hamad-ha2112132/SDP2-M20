/*
 * ============================================================================
 *  Smart Plant Diagnostic System  —  ESP32  (USB + Bluetooth)
 *  CALIBRATED to this build's sensors.
 * ============================================================================
 *  LCD:
 *    LINE 1 -> live DATA, rolling through 3 pages (temp/hum, soil, light)
 *    LINE 2 -> the plant's message for the current page
 *
 *  Fan: single threshold. Above TEMP_HOT the relay turns the fan ON,
 *  below it the fan turns OFF.
 *
 *  Output: the same JSON line goes to USB serial AND Bluetooth.
 *
 *  ---------------------------------------------------------------------------
 *  WIRING
 *  ---------------------------------------------------------------------------
 *  DHT11  DATA -> GPIO 4     VCC -> 3.3V   GND -> GND
 *  RELAY  IN   -> GPIO 26    VCC -> 5V     GND -> GND   (fan on its own supply)
 *  LCD    SDA  -> GPIO 21    SCL -> GPIO 22
 *  LDR    node -> GPIO 34    (3.3V - LDR - node - 10k - GND)
 *  SOIL   AOUT -> GPIO 35    VCC -> 3.3V   GND -> GND   (D0 not used)
 *  Baud: 115200
 *
 *  BUILD SETTING: Tools > Partition Scheme > "Huge APP (3MB No OTA/1MB SPIFFS)"
 * ============================================================================
 */

#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <DHT.h>
#include <BluetoothSerial.h>

// ---------------- Pin configuration ----------------
#define DHT_PIN     4
#define DHT_TYPE    DHT11
#define RELAY_PIN   26
#define LDR_PIN     34
#define SOIL_PIN    35
#define I2C_SDA     21
#define I2C_SCL     22

#define BT_NAME     "SmartPlant"

// ---------------- Interaction thresholds ----------------
const float TEMP_HOT     = 30.0;   // above this -> fan ON + "Too hot for me!"
const float TEMP_COLD    = 15.0;   // at or below this -> "Too cold for me!"
const int   LIGHT_LOW    = 50;     // light % below this -> "Take me to sun!"
const int   SOIL_DRY_PCT = 30;     // soil % below this  -> "Water me!"

const bool  RELAY_ACTIVE_LOW = true;  // set false if your relay is active-HIGH

// ---------------- Sensor calibration (measured on this build) ----------------
// Soil: 4095 in open air, ~1800 in a glass of water
const int SOIL_DRY_RAW  = 4095;   // dry  -> 0%
const int SOIL_WET_RAW  = 1800;   // wet  -> 100%

// Light: ~2150 covered by hand, 4095 in room light
const int LIGHT_DARK_RAW  = 2150;   // dark   -> 0%
const int LIGHT_BRIGHT_RAW = 4095;  // bright -> 100%

// Timing
const unsigned long SAMPLE_MS = 2000;
const unsigned long PAGE_MS   = 3000;

// ---------------- Objects & state ----------------
LiquidCrystal_I2C lcd(0x27, 16, 2);   // try 0x3F if the screen stays blank
DHT dht(DHT_PIN, DHT_TYPE);
BluetoothSerial SerialBT;

bool fanOn = false;
unsigned long lastSample = 0;
unsigned long lastPage   = 0;
uint8_t page = 0;                     // 0 = temp/hum, 1 = soil, 2 = light

float gTemp = 0, gHum = 0;
int   gSoil = 0, gLight = 0;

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

void sendBoth(const String &line) {
  Serial.println(line);
  if (SerialBT.hasClient()) SerialBT.println(line);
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
  SerialBT.begin(BT_NAME);
  Serial.println("Bluetooth started. Pair with: " BT_NAME);

  pinMode(RELAY_PIN, OUTPUT);
  setRelay(false);
  analogReadResolution(12);
  dht.begin();

  Wire.begin(I2C_SDA, I2C_SCL);
  lcd.init();
  lcd.backlight();
  lcd.setCursor(0, 0); lcd.print("  Smart Plant  ");
  lcd.setCursor(0, 1); lcd.print("  Hello there!  ");
  delay(1500);
  lcd.clear();
}

// ---------------- Main loop ----------------
void loop() {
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

    gTemp = t; gHum = h; gSoil = soilPct; gLight = lightPct;

    String json = "{\"temp\":" + String(t, 1)
                + ",\"hum\":"   + String((int)h)
                + ",\"soil\":"  + String(soilPct)
                + ",\"light\":" + String(lightPct)
                + ",\"fan\":"   + String(fanOn ? 1 : 0)
                + ",\"msg\":\"" + String(overallMessage(t, soilPct, lightPct)) + "\"}";
    sendBoth(json);

    drawLcd();
  }

  if (now - lastPage >= PAGE_MS) {
    lastPage = now;
    page = (page + 1) % 3;
    drawLcd();
  }
}