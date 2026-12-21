/*
 * 变形金刚 · 第一阶段 —— ESP32 轮式底盘控制器（Arduino-ESP32）
 * ---------------------------------------------------------------------------
 * 分工：大脑（电脑）通过 Wi-Fi TCP 发文本指令；ESP32 只管电机、遥测与安全底线。
 *
 * 协议（每行一条，\n 结尾）：
 *   大脑 → ESP32 :  MOVE <linear> <angular>      / STOP / PING
 *                    linear ∈ [-0.25, 0.25]  正=前进
 *                    angular ∈ [-0.30, 0.30] 正=左转（右轮快、左轮慢）
 *   ESP32 → 大脑 :  {"type":"telemetry","distance_cm":..,"battery":..,"collision":false,
 *                    "encoders":[0,0],"moving":true,"linear":..,"angular":..,"ts":ms}
 *                   {"type":"stopped","reason":"command|timeout|obstacle|disconnect"}
 *
 * 安全底线（不依赖电脑或大模型）：
 *   1) 看门狗：移动中超过 WATCHDOG_MS 没收到新的 MOVE → 立即停车；
 *   2)（可选）超声/ToF：前进时前方距离 < OBSTACLE_CM → 立即停车；
 *   3) 客户端断开 → 立即停车；
 *   4) 上电先停车；所有输入限幅。
 *
 * ⚠ 本文件尚未经真机编译与通电验证（开发机无 Arduino 工具链与硬件）。
 *   由人类伙伴核对引脚、烧录、接线并确认安全后再通电！
 *
 * 参考接线（TB6612FNG 模块，按你手里模块的丝印核对）：
 *   TB6612 VM   → 底盘电池正极（经电源开关；电压必须在电机额定范围内）
 *   TB6612 VCC  → ESP32 3V3
 *   TB6612 GND  → ESP32 GND 与电池负极 共地
 *   TB6612 STBY → GPIO13（代码拉高；建议同时接一个手动急停开关到 GND，按下拉低即断输出）
 *   PWMA → GPIO25   AIN1 → GPIO26   AIN2 → GPIO27    左电机
 *   PWMB → GPIO32   BIN1 → GPIO33   BIN2 → GPIO14    右电机
 *   AO1/AO2 → 左电机两端；BO1/BO2 → 右电机两端
 *   ⚠ 绝不能用 ESP32 的 3V3 给电机供电；电机电源只走电池 → TB6612 VM。
 *   ⚠ 若使用 HC-SR04（5V）：ECHO 必须经分压（如 1kΩ+2kΩ）降到 3.3V 再进 ESP32；
 *     默认 USE_ULTRASONIC=0，确认分压后再改成 1。
 */

#include <WiFi.h>

// ============================ 需要你填写 / 确认 ============================
static const char *WIFI_SSID = "WIFI_SSID";   // ← 改成你的 2.4GHz Wi-Fi 名称
static const char *WIFI_PASS = "WIFI_PASS";   // ← 改成你的 Wi-Fi 密码
static const uint16_t TCP_PORT = 3333;

// 引脚（可改，但要与接线一致；避开 GPIO6-11 闪存脚与仅输入脚 34-39）
static const int PIN_PWMA = 25, PIN_AIN1 = 26, PIN_AIN2 = 27;  // 左电机
static const int PIN_PWMB = 32, PIN_BIN1 = 33, PIN_BIN2 = 14;  // 右电机
static const int PIN_STBY = 13;

// 可选超声测距（默认关闭）
#define USE_ULTRASONIC 0
static const int PIN_TRIG = 5;
static const int PIN_ECHO = 18;

// 安全参数
static const float MAX_LINEAR = 0.25f;
static const float MAX_TURN = 0.30f;
static const uint32_t WATCHDOG_MS = 500;      // 失联超时（与大脑 keepalive 150ms 配套）
static const float OBSTACLE_CM = 25.0f;
static const uint32_t TELEMETRY_MS = 200;
static const float DEADZONE = 0.02f;
static const int PWM_MAX = 255;
// =========================================================================

WiFiServer server(TCP_PORT);
WiFiClient client;

float linearCmd = 0.0f;
float angularCmd = 0.0f;
bool moving = false;
uint32_t lastCmdMs = 0;
String rxBuf = "";

#if USE_ULTRASONIC
float distanceCm = 400.0f;
uint32_t lastSonarMs = 0;
#endif

// ---------- 电机 ----------
void writeMotor(int pwmPin, int in1Pin, int in2Pin, float v) {
  if (v > 1.0f) v = 1.0f;
  if (v < -1.0f) v = -1.0f;
  if (fabsf(v) < DEADZONE) v = 0.0f;
  if (v > 0.0f) {
    digitalWrite(in1Pin, HIGH);
    digitalWrite(in2Pin, LOW);
  } else if (v < 0.0f) {
    digitalWrite(in1Pin, LOW);
    digitalWrite(in2Pin, HIGH);
  } else {
    digitalWrite(in1Pin, LOW);
    digitalWrite(in2Pin, LOW);
  }
  analogWrite(pwmPin, (int)(fabsf(v) * PWM_MAX));
}

void applyMix(float lin, float ang) {
  // 差速混控：正 angular = 左转 → 右轮 = lin + ang，左轮 = lin - ang
  float leftSpeed = lin - ang;
  float rightSpeed = lin + ang;
  float peak = fmaxf(fabsf(leftSpeed), fabsf(rightSpeed));
  if (peak > 1.0f) { leftSpeed /= peak; rightSpeed /= peak; }
  writeMotor(PIN_PWMA, PIN_AIN1, PIN_AIN2, leftSpeed);
  writeMotor(PIN_PWMB, PIN_BIN1, PIN_BIN2, rightSpeed);
}

// ---------- 遥测 ----------
void sendLine(const String &payload) {
  if (client && client.connected()) {
    client.print(payload);
    client.print("\n");
  }
}

void sendStopped(const char *reason) {
  String s = String("{\"type\":\"stopped\",\"reason\":\"") + reason + "\",\"ts\":" + String(millis()) + "}";
  sendLine(s);
}

void sendTelemetry() {
  float dist = 400.0f;
#if USE_ULTRASONIC
  dist = distanceCm;
#endif
  String t = String("{\"type\":\"telemetry\",\"distance_cm\":") + String(dist, 1)
           + ",\"battery\":-1,\"collision\":false,\"encoders\":[0,0]"
           + ",\"moving\":" + (moving ? "true" : "false")
           + ",\"linear\":" + String(linearCmd, 3)
           + ",\"angular\":" + String(angularCmd, 3)
           + ",\"ts\":" + String(millis()) + "}";
  sendLine(t);
}

// ---------- 停车（安全底线） ----------
void stopMotors(const char *reason) {
  bool wasMoving = moving;
  linearCmd = 0.0f;
  angularCmd = 0.0f;
  moving = false;
  applyMix(0.0f, 0.0f);
  if (wasMoving) {
    sendStopped(reason);
  }
}

// ---------- 指令解析 ----------
void handleLine(String line) {
  line.trim();
  if (line.length() == 0) return;
  if (line.startsWith("MOVE")) {
    float lin = 0.0f, ang = 0.0f;
    int n = sscanf(line.c_str(), "MOVE %f %f", &lin, &ang);
    if (n < 2) return;
    if (isnan(lin) || isnan(ang)) return;
    lin = fmaxf(-MAX_LINEAR, fminf(MAX_LINEAR, lin));
    ang = fmaxf(-MAX_TURN, fminf(MAX_TURN, ang));
    linearCmd = lin;
    angularCmd = ang;
    moving = (fabsf(lin) > 0.0001f) || (fabsf(ang) > 0.0001f);
    lastCmdMs = millis();
    applyMix(lin, ang);
  } else if (line.startsWith("STOP")) {
    stopMotors("command");
  } else if (line.startsWith("PING")) {
    sendLine(String("{\"type\":\"pong\",\"ts\":") + String(millis()) + "}");
  }
}

void pollClient() {
  if (!client || !client.connected()) {
    if (client) { stopMotors("disconnect"); client.stop(); }
    WiFiClient fresh = server.accept();  // Arduino-ESP32 4.x：available() 已弃用，更名为 accept()
    if (fresh) {
      client = fresh;
      rxBuf = "";
      Serial.println("[esp32] brain connected");
    }
    return;
  }
  while (client.available() > 0) {
    char c = (char)client.read();
    if (c == '\n') {
      handleLine(rxBuf);
      rxBuf = "";
    } else if (c != '\r') {
      rxBuf += c;
      if (rxBuf.length() > 96) rxBuf = "";  // 防止异常输入撑爆内存
    }
  }
}

#if USE_ULTRASONIC
void pollSonar() {
  uint32_t now = millis();
  if (now - lastSonarMs < 60) return;
  lastSonarMs = now;
  digitalWrite(PIN_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_TRIG, LOW);
  unsigned long echoUs = pulseIn(PIN_ECHO, HIGH, 20000UL);
  if (echoUs == 0) {
    distanceCm = 400.0f;  // 无回波：视为远处（不误触发）
  } else {
    distanceCm = echoUs * 0.0343f / 2.0f;
  }
}
#endif

// ---------- 初始化 ----------
void setup() {
  Serial.begin(115200);
  pinMode(PIN_PWMA, OUTPUT); pinMode(PIN_AIN1, OUTPUT); pinMode(PIN_AIN2, OUTPUT);
  pinMode(PIN_PWMB, OUTPUT); pinMode(PIN_BIN1, OUTPUT); pinMode(PIN_BIN2, OUTPUT);
  pinMode(PIN_STBY, OUTPUT);
  digitalWrite(PIN_STBY, HIGH);
  stopMotors("boot");
#if USE_ULTRASONIC
  pinMode(PIN_TRIG, OUTPUT);
  pinMode(PIN_ECHO, INPUT);
  digitalWrite(PIN_TRIG, LOW);
#endif

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("[esp32] connecting to WiFi");
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 20000) {
    delay(300);
    Serial.print(".");
    stopMotors("boot");
  }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("[esp32] ready, IP=");
    Serial.println(WiFi.localIP());
  } else {
    Serial.println("[esp32] WiFi connect timeout, will retry in loop");
  }
  server.begin();
  server.setNoDelay(true);
  lastCmdMs = millis();
}

// ---------- 主循环 ----------
void loop() {
  // WiFi 掉线重连（期间电机必须停）
  static uint32_t lastWifiTry = 0;
  if (WiFi.status() != WL_CONNECTED) {
    stopMotors("wifi_lost");
    if (millis() - lastWifiTry > 5000) {
      lastWifiTry = millis();
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASS);
    }
  }

  pollClient();

  // 看门狗：移动中失联 → 立即停
  if (moving && (uint32_t)(millis() - lastCmdMs) > WATCHDOG_MS) {
    stopMotors("timeout");
  }

#if USE_ULTRASONIC
  pollSonar();
  if (moving && linearCmd > 0.02f && distanceCm < OBSTACLE_CM) {
    stopMotors("obstacle");
  }
#endif

  // 遥测
  static uint32_t lastTelemetry = 0;
  if (millis() - lastTelemetry >= TELEMETRY_MS) {
    lastTelemetry = millis();
    sendTelemetry();
  }
}
