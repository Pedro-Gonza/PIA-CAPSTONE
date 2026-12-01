/*
  ESP32 - 9x WS2812B NeoPixel control via serial
  DIN : GPIO 14

  Serial commands (115200 baud):
    o : all LEDs ON, white, full brightness  -> replies "ON"
    f : all LEDs OFF                         -> replies "OFF"
*/

#include <Adafruit_NeoPixel.h>

const int LED_PIN   = 14;
const int NUM_LEDS  = 9;

Adafruit_NeoPixel strip(NUM_LEDS, LED_PIN, NEO_GRB + NEO_KHZ800);

void setAll(uint8_t r, uint8_t g, uint8_t b) {
  for (int i = 0; i < NUM_LEDS; i++) {
    strip.setPixelColor(i, strip.Color(r, g, b));
  }
  strip.show();
}

void setup() {
  Serial.begin(115200);
  strip.begin();
  strip.setBrightness(255);   // full brightness
  setAll(0, 0, 0);            // start OFF (clears any boot glitch)
}

void loop() {
  if (!Serial.available()) return;

  char c = Serial.read();
  switch (c) {
    case 'o':
      setAll(255, 255, 255);
      Serial.println("ON");
      break;
    case 'f':
      setAll(0, 0, 0);
      Serial.println("OFF");
      break;
    default:
      break;  // ignore newlines and unknown chars
  }
}