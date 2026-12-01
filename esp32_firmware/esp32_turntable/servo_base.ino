/*
  ESP32 WROVER - Continuous servo (MG996R) step sequence with IR home sensor
  Servo signal : GPIO 18  (50 Hz, 1500 us = stop)
  IR sensor    : GPIO 4   (HIGH = no obstruction = ALIGNED, LOW = obstructed = MISALIGNED)

  Serial commands (115200 baud):
    g : run step sequence (7 steps x 45 deg, then return CCW and stay there)
        replies "AF" and does nothing if the plate is not aligned at start
    s : emergency stop during 'g' or 'h' - stops the servo immediately, replies "ES"
    h : find home (realign using alternating nudges)
    a : tiny counter-clockwise motion, reports alignment
    d : tiny clockwise motion, reports alignment
    c : deadband test (prints "C <offset>" while stepping speeds) - for tuning only

  Works with ESP32 Arduino core 2.x and 3.x.
*/

// ---------------- PINS ----------------
const int SERVO_PIN = 18;
const int IR_PIN    = 4;

// ---------------- SERVO CONFIG ----------------
const int SERVO_FREQ_HZ = 50;
const int SERVO_RES_BITS = 16;
const int SERVO_CHANNEL = 0;          // only used by core 2.x

const int STOP_US = 1500;             // stop pulse
const int CW_US   = 1000;             // clockwise speed  (<1500 = CW on most servos; swap if yours is reversed)
const int CCW_US  = 2000;             // counter-clockwise speed

// ---------------- CALIBRATION (tune these!) ----------------
// Continuous servos have no position feedback, so rotation is time based.
// Adjust STEP_MS until one step is exactly 45 degrees at the speed above.
const unsigned long STEP_MS      = 150;   // time to rotate 45 degrees
const int           NUM_STEPS    = 7;
const unsigned long RETURN_MS    = (STEP_MS * NUM_STEPS)+230 ; // return trip (adjust if it consistently over/undershoots)

const unsigned long PAUSE_HALF_MS = 1000; // 2 s pause = 2 x 1 s, validation char in between
const char          STEP_DONE_CHAR = 'K'; // validation char sent after each completed step

// ---------------- REALIGNMENT CONFIG ----------------
const unsigned long SETTLE_MS     = 400;  // wait after stopping before reading the sensor
const unsigned long SERVO_PERIOD_MS = 1000UL / SERVO_FREQ_HZ; // 20 ms: the servo only sees one pulse per period

// Homing = automated 'a'/'d': one nudge, wait for the plate to stop, check the sensor, repeat.
// Each nudge is smaller than the home window, so stepping can't jump over it.
// Search pattern (in nudges, + = first direction): +L, -L, +2L, -2L, +3L ... until found.
// Continuous MG996Rs have a wide deadband around 1500 us (yours ~200-220 us, see 'c').
const int           FINE_OFFSET_US    = 500;  // nudge speed; 500 = full speed, same as 'a'/'d'
const int           FINE_PULSES       = 1;    // servo pulses per nudge (1 pulse = 20 ms)
const unsigned long HOME_SETTLE_MS    = 250;  // wait after each nudge before reading (400 same as 'a'/'d'); try 250 for speed
const unsigned long HOME_CONFIRM_MS   = 300;  // re-check this long after first seeing home, to reject coasting through it
const int           HOME_LEG_NUDGES   = 4;    // L: nudges in the first leg
const int           HOME_MAX_LEGS     = 10;   // 10 legs = up to 5 x L nudges each side of the start
const int           HOME_DEFAULT_DIR  = +1;   // +1 = search CCW first, -1 = CW first (learned automatically after a success)

const int           TINY_PULSES       = 1;    // pulses for 'a' / 'd' commands (at FINE_OFFSET_US speed)

int homeFirstDir = HOME_DEFAULT_DIR;          // side where home was last found; next search starts there

// ---------------- EMERGENCY STOP ----------------
bool estopArmed = false;   // true only while 'g' or 'h' is running
bool estop      = false;   // set when 's' is received during 'g' / 'h'

// ---------------- HELPERS ----------------
void setServoUs(int us) {
  uint32_t duty = (uint32_t)((uint64_t)us * ((1UL << SERVO_RES_BITS) - 1) / (1000000UL / SERVO_FREQ_HZ));
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcWrite(SERVO_PIN, duty);
#else
  ledcWrite(SERVO_CHANNEL, duty);
#endif
}

void stopServo() { setServoUs(STOP_US); }

bool isAligned() {
  // HIGH = nothing in front of sensor = plate aligned at home
  return digitalRead(IR_PIN) == HIGH;
}

// Wait ms. While 'g' / 'h' runs, it also watches serial for 's': on 's' the servo stops
// at once, "ES" is sent, and it returns false so the caller can bail out.
// Outside 'g' / 'h' it is a plain delay (so 'a' / 'd' / 'c' behave exactly as before).
bool waitMs(unsigned long ms) {
  if (!estopArmed) {
    delay(ms);
    return true;
  }
  unsigned long startUs = micros();
  for (;;) {
    while (Serial.available()) {
      if (Serial.read() == 's' && !estop) {
        stopServo();
        estop = true;
        Serial.println("ES");
      }
    }
    if (estop) return false;
    if (micros() - startUs >= ms * 1000UL) return true;
    yield();
  }
}

// Move for a given time then stop and let it settle. Returns false if emergency-stopped.
bool moveFor(int pulseUs, unsigned long ms) {
  setServoUs(pulseUs);
  if (!waitMs(ms)) return false;
  stopServo();
  return waitMs(SETTLE_MS);
}

// Reads sensor several times to reject noise; true only if consistently aligned
bool alignedStable() {
  for (int i = 0; i < 5; i++) {
    if (!isAligned()) return false;
    delay(10);
  }
  return true;
}

// dir: +1 = CCW, -1 = CW. Follows whatever CW_US / CCW_US say, so swapping them still works.
int speedPulse(int dir, int offsetUs) {
  int ccwSign = (CCW_US > STOP_US) ? 1 : -1;
  return STOP_US + dir * ccwSign * offsetUs;
}

// Exactly n servo pulses of motion. The LEDC duty change takes effect at the next PWM
// period, so a duration that is a whole multiple of 20 ms always gives the same pulse count.
// (A 15 ms move can give 0 or 1 pulses, so it is random whether the servo moves.)
void nudgePulses(int pulseUs, int n, unsigned long settleMs) {
  setServoUs(pulseUs);
  waitMs((unsigned long)n * SERVO_PERIOD_MS);
  stopServo();
  waitMs(settleMs);
}

// Home only counts if it is still there a moment later (plate fully stopped, not drifting).
bool confirmedHome() {
  if (!alignedStable()) return false;
  if (!waitMs(HOME_CONFIRM_MS)) return false;
  return alignedStable();
}

bool findHome() {
  if (confirmedHome()) {
    Serial.println("HOK");
    return true;
  }
  if (estop) return false;

  int pos = 0;                 // position in nudges relative to start (+ = homeFirstDir side)
  int side = +1;
  for (int leg = 1; leg <= HOME_MAX_LEGS; leg++) {
    int target = side * ((leg + 1) / 2) * HOME_LEG_NUDGES;   // +L, -L, +2L, -2L ...
    while (pos != target) {
      int step = (target > pos) ? 1 : -1;
      nudgePulses(speedPulse(step * homeFirstDir, FINE_OFFSET_US), FINE_PULSES, HOME_SETTLE_MS);
      pos += step;
      if (estop) return false;
      if (confirmedHome()) {
        if (pos != 0) homeFirstDir = (pos > 0) ? homeFirstDir : -homeFirstDir; // remember which side it was
        Serial.println("HOK");
        return true;
      }
      if (estop) return false;
    }
    side = -side;
  }

  stopServo();
  Serial.println("E");
  return false;
}

void runStepSequence() {
  if (!waitMs(PAUSE_HALF_MS)) return;
  Serial.print(STEP_DONE_CHAR);
  if (!waitMs(PAUSE_HALF_MS)) return;
  for (int i = 1; i <= NUM_STEPS; i++) {
    if (!moveFor(CW_US, STEP_MS)) return;   // 45 degree step (includes small settle time)
    if (!waitMs(PAUSE_HALF_MS)) return;
    Serial.print(STEP_DONE_CHAR);     // validation char
    Serial.flush();
    if (!waitMs(PAUSE_HALF_MS)) return;
  }

  // Return home (reverse direction) and stay there - no auto-homing
  if (!moveFor(CCW_US, RETURN_MS)) return;
  Serial.println();
}

void tinyMove(int pulseUs, const char* label) {
  int dir = (pulseUs == CCW_US) ? +1 : -1;
  nudgePulses(speedPulse(dir, FINE_OFFSET_US), TINY_PULSES, SETTLE_MS);
  Serial.println(isAligned() ? "AT" : "AF");
}

// 'c' : deadband test. For each speed offset, turns CCW then CW briefly (net ~zero travel)
// and prints the offset first. Watch for the first number where the plate clearly moves.
void deadbandTest() {
  for (int off = 20; off <= 500; off += 20) {
    Serial.print("C ");
    Serial.println(off);
    setServoUs(speedPulse(+1, off));
    delay(300);
    stopServo();
    delay(300);
    setServoUs(speedPulse(-1, off));
    delay(300);
    stopServo();
    delay(500);
  }
  Serial.println("C done");
}

void setup() {
  Serial.begin(115200);
  pinMode(IR_PIN, INPUT);

#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcAttach(SERVO_PIN, SERVO_FREQ_HZ, SERVO_RES_BITS);
#else
  ledcSetup(SERVO_CHANNEL, SERVO_FREQ_HZ, SERVO_RES_BITS);
  ledcAttachPin(SERVO_PIN, SERVO_CHANNEL);
#endif

  stopServo();
  delay(500);
  Serial.println(isAligned() ? "AT" : "AF");
}

void loop() {
  if (!Serial.available()) return;

  char c = Serial.read();
  switch (c) {
    case 'g':
      if (!alignedStable()) {           // only start from home
        Serial.println("AF");
        break;
      }
      estop = false;
      estopArmed = true;
      runStepSequence();
      estopArmed = false;
      // Discard anything received while the sequence was running
      while (Serial.available()) Serial.read();
      break;
    case 'h':
      estop = false;
      estopArmed = true;
      findHome();
      estopArmed = false;
      break;
    case 'a':
      tinyMove(CCW_US, "a");
      break;
    case 'd':
      tinyMove(CW_US, "d");
      break;
    case 'c':
      deadbandTest();
      break;
    default:
      break; // ignore newlines and unknown chars
  }
}
