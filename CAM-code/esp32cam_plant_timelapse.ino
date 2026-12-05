#include "esp_camera.h"
#include "img_converters.h"     // frame2jpg() — software JPEG encoder
#include "FS.h"
#include "SD_MMC.h"

// ---------------- Flash LED ----------------
#define FLASH_LED_PIN   4

// ---------------- How often to take a photo ----------------
const unsigned long PHOTO_INTERVAL_MS = 3600000UL;   // 1 hour (3,600,000 ms)

// ---------------- JPEG quality for software encoder (0-100, higher = better)
const int JPEG_QUALITY = 80;

// ---------------- Camera pins: AI-Thinker ESP32-CAM ----------------
#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22

unsigned long lastPhoto = 0;
int photoCount = 0;              // next photo number

// ---------------- Camera init (RAW RGB565, not hardware JPEG) ----------------
bool startCamera() {
  camera_config_t config;
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer   = LEDC_TIMER_0;
  config.pin_d0       = Y2_GPIO_NUM;
  config.pin_d1       = Y3_GPIO_NUM;
  config.pin_d2       = Y4_GPIO_NUM;
  config.pin_d3       = Y5_GPIO_NUM;
  config.pin_d4       = Y6_GPIO_NUM;
  config.pin_d5       = Y7_GPIO_NUM;
  config.pin_d6       = Y8_GPIO_NUM;
  config.pin_d7       = Y9_GPIO_NUM;
  config.pin_xclk     = XCLK_GPIO_NUM;
  config.pin_pclk     = PCLK_GPIO_NUM;
  config.pin_vsync    = VSYNC_GPIO_NUM;
  config.pin_href     = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn     = PWDN_GPIO_NUM;
  config.pin_reset    = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_RGB565;        // RAW — supported by all sensors
  config.grab_mode    = CAMERA_GRAB_WHEN_EMPTY;
  config.fb_location  = CAMERA_FB_IN_PSRAM;
  config.fb_count     = 1;

  // RGB565 uses 2 bytes/pixel, so keep the frame small enough to fit in RAM.
  if (psramFound()) {
    config.frame_size = FRAMESIZE_VGA;   // 640x480 (~600 KB)
  } else {
    config.frame_size = FRAMESIZE_QVGA;  // 320x240 (~150 KB)
  }

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("Camera init failed: 0x%x\n", err);
    return false;
  }

  // Report which sensor is on the board (handy for identifying the chip)
  sensor_t* s = esp_camera_sensor_get();
  if (s) Serial.printf("Camera sensor PID: 0x%02x\n", s->id.PID);

  return true;
}

// ---------------- Find the next free photo number ----------------
int findNextNumber() {
  int n = 1;
  while (SD_MMC.exists(("/" + String(n) + ".jpg").c_str())) n++;
  return n;
}

// ---------------- Take one photo (flash ON), convert to JPEG, save ----------
void takeAndSavePhoto() {
  digitalWrite(FLASH_LED_PIN, HIGH);
  delay(150);

  camera_fb_t* fb = esp_camera_fb_get();
  // drop one frame and grab again so the image is taken with the flash lit
  if (fb) { esp_camera_fb_return(fb); fb = esp_camera_fb_get(); }

  if (!fb) {
    Serial.println("Capture failed");
    digitalWrite(FLASH_LED_PIN, LOW);
    return;
  }

  // Convert the RAW frame to JPEG in software
  uint8_t* jpgBuf = NULL;
  size_t   jpgLen = 0;
  bool ok = frame2jpg(fb, JPEG_QUALITY, &jpgBuf, &jpgLen);
  esp_camera_fb_return(fb);            // raw frame no longer needed

  if (!ok) {
    Serial.println("JPEG conversion failed");
    digitalWrite(FLASH_LED_PIN, LOW);
    return;
  }

  String path = "/" + String(photoCount) + ".jpg";
  File file = SD_MMC.open(path.c_str(), FILE_WRITE);
  if (!file) {
    Serial.println("Failed to open file for writing: " + path);
  } else {
    file.write(jpgBuf, jpgLen);
    file.close();
    Serial.println("Saved: " + path + "  (" + String(jpgLen) + " bytes)");
    photoCount++;
  }

  free(jpgBuf);                        // free the JPEG buffer frame2jpg made
  digitalWrite(FLASH_LED_PIN, LOW);    // flash off
}

// ---------------- Setup ----------------
void setup() {
  Serial.begin(115200);
  delay(1000);

  pinMode(FLASH_LED_PIN, OUTPUT);
  digitalWrite(FLASH_LED_PIN, LOW);

  if (!startCamera()) {
    Serial.println("Halting — camera not available.");
    while (true) delay(1000);
  }

  // SD card in 1-bit mode (keeps GPIO4 free for the flash LED)
  if (!SD_MMC.begin("/sdcard", true)) {
    Serial.println("SD Card mount failed");
    while (true) delay(1000);
  }
  if (SD_MMC.cardType() == CARD_NONE) {
    Serial.println("No SD card found");
    while (true) delay(1000);
  }
  Serial.println("SD card ready.");

  photoCount = findNextNumber();
  Serial.println("Starting at photo number " + String(photoCount));

  // First photo right away, then every hour.
  takeAndSavePhoto();
  lastPhoto = millis();
}

// ---------------- Main loop ----------------
void loop() {
  if (millis() - lastPhoto >= PHOTO_INTERVAL_MS) {
    lastPhoto = millis();
    takeAndSavePhoto();
  }
}