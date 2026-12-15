#include <SPI.h>
#include <Adafruit_GFX.h>
#include <Adafruit_GC9A01A.h>

// Shared SPI/DC/RST wiring; every screen has an independent chip-select.
#define TFT1_CS  D1
#define TFT2_CS  D4
#define TFT3_CS  D5
#define TFT_RST  D2
#define TFT_DC   D3

Adafruit_GC9A01A tft1(TFT1_CS, TFT_DC, TFT_RST);
Adafruit_GC9A01A tft2(TFT2_CS, TFT_DC, TFT_RST);
Adafruit_GC9A01A tft3(TFT3_CS, TFT_DC, TFT_RST);
Adafruit_GC9A01A *displays[] = { &tft1, &tft2, &tft3 };
const uint8_t DISPLAY_COUNT = sizeof(displays) / sizeof(displays[0]);

const int SCREEN_W = 240;
const int SCREEN_H = 240;
const int CENTER_X = SCREEN_W / 2;
const int CENTER_Y = SCREEN_H / 2;

GFXcanvas16 canvas(SCREEN_W, SCREEN_H);

// Colors (RGB565)
#define COL_SCLERA    0xFFFF // White
#define COL_IRIS      0x04DF // Cyan/Blue
#define COL_IRIS_RING 0x0293 // Darker Blue
#define COL_PUPIL     0x0000 // Black
#define COL_EYELID    0x18E3 // Dark Slate

float pupilX = 0, pupilY = 0;
int targetX = 0, targetY = 0;

int lidHeight = 0;      // 0 = open, 125 = closed
int blinkDir = 0;       // 0 = idle, 1 = closing, -1 = opening
unsigned long lastBlink = 0;
unsigned long nextBlink = 3000;
unsigned long lastLook = 0;
unsigned long nextLook = 1500;

void setup() {
  pinMode(TFT1_CS, OUTPUT);
  pinMode(TFT2_CS, OUTPUT);
  pinMode(TFT3_CS, OUTPUT);
  digitalWrite(TFT1_CS, HIGH);
  digitalWrite(TFT2_CS, HIGH);
  digitalWrite(TFT3_CS, HIGH);
  SPI.begin();

  for (uint8_t i = 0; i < DISPLAY_COUNT; i++) {
    displays[i]->begin();
    displays[i]->setRotation(0);
    displays[i]->fillScreen(GC9A01A_BLACK);
  }
}

void loop() {
  unsigned long now = millis();

  // 1. Random blink trigger
  if (blinkDir == 0 && (now - lastBlink > nextBlink)) {
    blinkDir = 1;
    lastBlink = now;
    nextBlink = random(2000, 6000);
  }

  // 2. Eyelid animation
  if (blinkDir == 1) {
    lidHeight += 24;
    if (lidHeight >= 125) {
      lidHeight = 125;
      blinkDir = -1;
    }
  } else if (blinkDir == -1) {
    lidHeight -= 20;
    if (lidHeight <= 0) {
      lidHeight = 0;
      blinkDir = 0;
    }
  }

  // 3. Random gaze saccades
  if (now - lastLook > nextLook) {
    targetX = random(-30, 31);
    targetY = random(-20, 21);
    lastLook = now;
    nextLook = random(1000, 3500);
  }

  pupilX += (targetX - pupilX) * 0.25;
  pupilY += (targetY - pupilY) * 0.25;

  // 4. Draw frame to canvas and push to display
  drawEye();
  for (uint8_t i = 0; i < DISPLAY_COUNT; i++) {
    displays[i]->drawRGBBitmap(0, 0, canvas.getBuffer(), SCREEN_W, SCREEN_H);
  }

  delay(20);
}

void drawEye() {
  canvas.fillScreen(COL_SCLERA);

  int ix = CENTER_X + (int)pupilX;
  int iy = CENTER_Y + (int)pupilY;

  // Iris and pupil
  canvas.fillCircle(ix, iy, 58, COL_IRIS_RING);
  canvas.fillCircle(ix, iy, 52, COL_IRIS);
  canvas.fillCircle(ix, iy, 26, COL_PUPIL);

  // Specular catchlights
  canvas.fillCircle(ix - 18, iy - 18, 9, GC9A01A_WHITE);
  canvas.fillCircle(ix - 8, iy - 26, 4, GC9A01A_WHITE);

  // Top and bottom eyelids
  if (lidHeight > 0) {
    canvas.fillRect(0, 0, SCREEN_W, lidHeight, COL_EYELID);
    canvas.fillRect(0, SCREEN_H - lidHeight, SCREEN_W, lidHeight, COL_EYELID);
    canvas.fillRect(0, lidHeight - 3, SCREEN_W, 3, GC9A01A_BLACK);
    canvas.fillRect(0, SCREEN_H - lidHeight, SCREEN_W, 3, GC9A01A_BLACK);
  }
}
