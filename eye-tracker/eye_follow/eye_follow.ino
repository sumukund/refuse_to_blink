// Liberating Spaces: animated eye that follows a person.
//
// Same drawing and blinking as the random-gaze sketch. The PC tracker
// (eye-tracker/tracker.py) sends gaze targets over USB serial, one per line:
//
//     x,y\n      x in -30..30, y in -20..20 (out-of-range values are clamped)
//
// While lines keep arriving, the pupil follows them. If no line arrives for
// TRACK_TIMEOUT_MS (nobody in view, or the tracker isn't running), the eye
// goes back to random saccades.

#include <SPI.h>
#include <Adafruit_GFX.h>
#include <Adafruit_GC9A01A.h>

// On ESP32 boards with native USB (XIAO ESP32S3/C3/C6), "Serial" is the USB
// port only when Tools > USB CDC On Boot is Enabled (the XIAO default).
#if defined(ARDUINO_USB_CDC_ON_BOOT) && !ARDUINO_USB_CDC_ON_BOOT
#warning "USB CDC On Boot is Disabled: Serial is the UART pins, not USB, so the eye will not hear the PC. Enable it under Tools."
#endif

// The displays share SPI clock/data plus DC and reset. Each display needs
// its own CS line so the other two stay deselected while it is updated.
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
#define COL_SCLERA    0x0194 // Deep Cobalt Blue (Outer glass body)
#define COL_IRIS_RING 0xFFFF // Pure White (Inner white ring)
#define COL_IRIS      0x05BC // Turquoise / Light Blue (Middle ring)
#define COL_PUPIL     0x0000 // Pure Black (Center dot)
#define COL_EYELID    0x0067 // Midnight Navy (Dark outer rim/eyelid)

float pupilX = 0, pupilY = 0;
int targetX = 0, targetY = 0;

int lidHeight = 0;      // 0 = open, 125 = closed
int blinkDir = 0;       // 0 = idle, 1 = closing, -1 = opening
unsigned long lastBlink = 0;
unsigned long nextBlink = 3000;
unsigned long lastLook = 0;
unsigned long nextLook = 1500;

// ---- Gaze input from the PC tracker ----
const unsigned long SERIAL_BAUD = 115200;     // ignored by native USB, used by UART bridges
const unsigned long TRACK_TIMEOUT_MS = 1500;  // fall back to random gaze after this much silence
const int TARGET_X_MAX = 30;
const int TARGET_Y_MAX = 20;

bool tracking = false;          // true while the PC is sending targets
unsigned long lastTrackMsg = 0; // millis() of the last valid line

char lineBuf[24];
uint8_t lineLen = 0;
bool lineOverflow = false;      // current line too long: ignore it until '\n'

void setup() {
  Serial.begin(SERIAL_BAUD);    // no while(!Serial): the eye must run without a PC

  // Keep every panel deselected while the shared SPI bus starts.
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

  // 0. Gaze targets from the PC (non-blocking)
  readSerialTargets(now);
  if (tracking && now - lastTrackMsg > TRACK_TIMEOUT_MS) {
    tracking = false;           // random saccades take over below
  }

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

  // 3. Random gaze saccades, only when nobody is being tracked
  if (!tracking && now - lastLook > nextLook) {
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

// Reads whatever bytes are waiting (never blocks) and applies every complete
// "x,y" line. Malformed or overlong lines are ignored.
void readSerialTargets(unsigned long now) {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();

    if (c == '\n' || c == '\r') {
      if (lineLen > 0 && !lineOverflow) {
        lineBuf[lineLen] = '\0';
        int x, y;
        if (parseTarget(lineBuf, x, y)) {
          targetX = constrain(x, -TARGET_X_MAX, TARGET_X_MAX);
          targetY = constrain(y, -TARGET_Y_MAX, TARGET_Y_MAX);
          lastTrackMsg = now;
          tracking = true;
        }
      }
      lineLen = 0;
      lineOverflow = false;
    } else if (lineLen < sizeof(lineBuf) - 1) {
      lineBuf[lineLen++] = c;
    } else {
      lineOverflow = true;
    }
  }
}

// Parses "<int>,<int>" with optional spaces. Returns false on anything else.
bool parseTarget(const char *s, int &x, int &y) {
  char *end;
  long vx = strtol(s, &end, 10);
  if (end == s) return false;
  while (*end == ' ') end++;
  if (*end != ',') return false;

  const char *p = end + 1;
  long vy = strtol(p, &end, 10);
  if (end == p) return false;
  while (*end == ' ') end++;
  if (*end != '\0') return false;

  // Clamp before narrowing so huge numbers can't wrap around.
  x = (int)constrain(vx, -1000L, 1000L);
  y = (int)constrain(vy, -1000L, 1000L);
  return true;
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
