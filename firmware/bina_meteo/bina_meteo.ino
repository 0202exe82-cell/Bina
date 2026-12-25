/*
  Домашняя метеостанция для Бины — ESP32-C3 Super Mini.

  Датчики (любой можно не подключать — в данных будет null):
    BMP180 (GY-68)   давление + температура в комнате   I2C: SDA = GPIO8, SCL = GPIO9, питание 3.3 В
    AM2301 (DHT21)   температура и влажность на улице    DATA = GPIO3 (+ резистор 10 кОм к 3.3 В, если на проводе его нет)
    DS18B20          точная температура на улице          DATA = GPIO2 + резистор 4.7 кОм к 3.3 В
    DHT11            влажность в комнате (необязательно) DATA = GPIO1
    Фоторезистор LM393 освещённость                      AO = GPIO0, питание 3.3 В (не 5 В!)
    TFT 1.8" ST7735  экран (необязательно, USE_TFT 1)    SCK=GPIO4, SDA=GPIO6, CS=GPIO7, DC=GPIO5, RST=GPIO10, BL/LED=3.3 В

  Плата в комнате у окна, AM2301 и DS18B20 — на проводе за окном, в тени.
  Бина читает http://bina-meteo.local/weather (или http://<IP>/weather — IP пишется в мониторе порта).

  Arduino IDE: плата «ESP32C3 Dev Module», USB CDC On Boot: Enabled.
  Библиотеки: Adafruit BMP085 Library, DHT sensor library (Adafruit), OneWire, DallasTemperature,
              для экрана — Adafruit ST7735 and ST7789 Library и Adafruit GFX.
*/
#include <WiFi.h>
#include <WebServer.h>
#include <ESPmDNS.h>
#include <Wire.h>
#include <time.h>
#include <Adafruit_BMP085.h>
#include <DHT.h>
#include <OneWire.h>
#include <DallasTemperature.h>

// ---------- настройки ----------
const char* WIFI_SSID = "ИМЯ_СЕТИ";
const char* WIFI_PASS = "ПАРОЛЬ";
const char* HOSTNAME  = "bina-meteo";        // адрес: http://bina-meteo.local
const char* TZ_INFO   = "MSK-3";             // часовой пояс для часов на экране (Москва)
#define USE_TFT        0                     // 1 — подключён экран ST7735
#define USE_DHT11      0                     // 1 — подключён DHT11 в комнате
#define LIGHT_INVERT   1                     // 1 — у модуля LM393 больше света = меньше напряжение (обычно так)
const float T_OUT_OFFSET = 0.0;              // поправки, если датчик врёт относительно градусника
const float T_IN_OFFSET  = 0.0;
const float H_OUT_OFFSET = 0.0;

// ---------- выводы ----------
#define PIN_SDA    8
#define PIN_SCL    9
#define PIN_AM2301 3
#define PIN_DS18   2
#define PIN_DHT11  1
#define PIN_LIGHT  0
#define TFT_SCK    4
#define TFT_MOSI   6
#define TFT_CS     7
#define TFT_DC     5
#define TFT_RST   10

Adafruit_BMP085 bmp;
DHT am2301(PIN_AM2301, DHT21);
#if USE_DHT11
DHT dht11(PIN_DHT11, DHT11);
#endif
OneWire oneWire(PIN_DS18);
DallasTemperature ds18(&oneWire);
WebServer server(80);

#if USE_TFT
#include <SPI.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ST7735.h>
Adafruit_ST7735 tft(&SPI, TFT_CS, TFT_DC, TFT_RST);
#endif

bool hasBmp = false;
float tOut = NAN, hOut = NAN, tIn = NAN, hIn = NAN, pHpa = NAN, light = NAN;
unsigned long lastRead = 0;

// ---------- измерения ----------
void readSensors() {
  float tDs = NAN;
  ds18.requestTemperatures();
  float v = ds18.getTempCByIndex(0);
  if (v > -55 && v < 85 && v != 85.0) tDs = v;       // 85 — значение «ещё не измерил», -127 — нет датчика

  float tAm = am2301.readTemperature();
  float hAm = am2301.readHumidity();

  tOut = !isnan(tDs) ? tDs : tAm;
  if (!isnan(tOut)) tOut += T_OUT_OFFSET;
  hOut = isnan(hAm) ? NAN : constrain(hAm + H_OUT_OFFSET, 0.0f, 100.0f);

  if (hasBmp) {
    pHpa = bmp.readPressure() / 100.0f;
    tIn  = bmp.readTemperature() + T_IN_OFFSET;
  }
#if USE_DHT11
  float h11 = dht11.readHumidity();
  hIn = isnan(h11) ? NAN : h11;
  if (!hasBmp) { float t11 = dht11.readTemperature(); tIn = isnan(t11) ? NAN : t11 + T_IN_OFFSET; }
#endif

  int raw = analogRead(PIN_LIGHT);                    // 0…4095
  float pct = raw * 100.0f / 4095.0f;
  light = LIGHT_INVERT ? 100.0f - pct : pct;
}

// число или null для JSON
String jnum(float v, int digits = 1) {
  if (isnan(v)) return "null";
  return String(v, digits);
}

void handleWeather() {
  String s = "{";
  s += "\"device\":\"bina-meteo\"";
  s += ",\"t_out\":" + jnum(tOut);
  s += ",\"h_out\":" + jnum(hOut, 0);
  s += ",\"t_in\":"  + jnum(tIn);
  s += ",\"h_in\":"  + jnum(hIn, 0);
  s += ",\"p_hpa\":" + jnum(pHpa);
  s += ",\"light\":" + jnum(light, 0);
  s += ",\"uptime\":" + String(millis() / 1000);
  s += ",\"rssi\":" + String(WiFi.RSSI());
  s += "}";
  server.sendHeader("Cache-Control", "no-store");
  server.send(200, "application/json", s);
}

String cell(const char* name, float v, const char* unit, int digits = 1) {
  return String("<tr><td>") + name + "</td><td>" + (isnan(v) ? String("—") : String(v, digits) + " " + unit) + "</td></tr>";
}

void handleRoot() {
  String s = "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
             "<meta http-equiv=refresh content=30><title>Метеостанция Бины</title>"
             "<style>body{font-family:sans-serif;margin:24px}td{padding:4px 12px}</style>"
             "<h2>Метеостанция Бины</h2><table>";
  s += cell("На улице", tOut, "°C");
  s += cell("Влажность на улице", hOut, "%", 0);
  s += cell("В комнате", tIn, "°C");
  s += cell("Влажность в комнате", hIn, "%", 0);
  s += cell("Давление", isnan(pHpa) ? NAN : pHpa * 0.750062f, "мм рт. ст.", 0);
  s += cell("Освещённость", light, "%", 0);
  s += "</table><p><a href=/weather>/weather</a> — данные для Бины</p>";
  server.send(200, "text/html; charset=utf-8", s);
}

// ---------- экран ----------
#if USE_TFT
void drawValue(int y, const char* label, float v, const char* unit, int digits, uint16_t color) {
  tft.fillRect(0, y, 160, 22, ST77XX_BLACK);
  tft.setTextColor(ST77XX_WHITE); tft.setTextSize(1); tft.setCursor(4, y + 7); tft.print(label);
  tft.setTextColor(color); tft.setTextSize(2); tft.setCursor(62, y + 3);
  if (isnan(v)) tft.print("--"); else { tft.print(v, digits); tft.setTextSize(1); tft.print(" "); tft.print(unit); }
}

void drawScreen() {
  struct tm t;
  tft.fillRect(0, 0, 160, 24, ST77XX_BLACK);
  tft.setTextColor(ST77XX_YELLOW); tft.setTextSize(2); tft.setCursor(4, 4);
  if (getLocalTime(&t, 10)) { char b[16]; strftime(b, sizeof b, "%H:%M", &t); tft.print(b); }
  else tft.print(WiFi.isConnected() ? "--:--" : "no WiFi");
  // латиница: стандартный шрифт GFX не содержит кириллицы
  drawValue(28,  "Out",   tOut, "C", 1, ST77XX_CYAN);
  drawValue(52,  "Hum",   hOut, "%", 0, ST77XX_GREEN);
  drawValue(76,  "Room",  tIn,  "C", 1, ST77XX_ORANGE);
  drawValue(100, "mmHg",  isnan(pHpa) ? NAN : pHpa * 0.750062f, "", 0, ST77XX_MAGENTA);
}
#endif

// ---------- запуск ----------
void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(HOSTNAME);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("Wi-Fi");
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) { delay(500); Serial.print("."); }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("Готово. Адрес для Бины: http://"); Serial.print(WiFi.localIP()); Serial.println("/weather");
  } else {
    Serial.println("Не подключилась к Wi-Fi — проверьте WIFI_SSID и WIFI_PASS (нужна сеть 2,4 ГГц)");
  }
}

void setup() {
  Serial.begin(115200);
  delay(300);
  Wire.begin(PIN_SDA, PIN_SCL);
  hasBmp = bmp.begin();
  Serial.println(hasBmp ? "BMP180: есть" : "BMP180: не найден (проверьте SDA/SCL и питание 3.3 В)");
  am2301.begin();
#if USE_DHT11
  dht11.begin();
#endif
  ds18.begin();
  ds18.setResolution(12);
  Serial.printf("DS18B20: найдено %d\n", ds18.getDeviceCount());
  analogReadResolution(12);
#if USE_TFT
  SPI.begin(TFT_SCK, -1, TFT_MOSI, TFT_CS);
  tft.initR(INITR_BLACKTAB);   // если цвета или края экрана неправильные — попробуйте INITR_GREENTAB
  tft.setRotation(1);
  tft.fillScreen(ST77XX_BLACK);
#endif
  connectWifi();
  configTzTime(TZ_INFO, "pool.ntp.org", "time.google.com");
  if (MDNS.begin(HOSTNAME)) MDNS.addService("http", "tcp", 80);
  server.on("/", handleRoot);
  server.on("/weather", handleWeather);
  server.begin();
  readSensors();
  lastRead = millis();
}

void loop() {
  server.handleClient();
  if (millis() - lastRead >= 10000) {          // DHT нельзя опрашивать чаще раза в 2 с
    lastRead = millis();
    readSensors();
#if USE_TFT
    drawScreen();
#endif
    if (WiFi.status() != WL_CONNECTED) WiFi.reconnect();
  }
  delay(2);
}
