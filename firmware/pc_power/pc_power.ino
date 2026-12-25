/*
  Включение ПК по Wi-Fi — NodeMCU ESP8266.

  Что умеет:
    * сам включает ПК, когда ваш телефон возвращается в домашнюю сеть (через ARRIVE_DELAY_S секунд);
    * кнопка «Включить» на странице http://pc-power.local;
    * будит ПК «магическим пакетом» Wake-on-LAN (ПК должен быть подключён кабелем);
    * по желанию — реле на кнопке питания (USE_RELAY 1): запасной способ включить, «Выключить» и «Принудительно».

  Как плата видит телефон и ПК: раз в 15 секунд спрашивает в сети «у кого этот IP?» (ARP). На такой запрос
  отвечает и спящий телефон, и включённый ПК. Поэтому телефону и ПК нужны постоянные IP — закрепите их в роутере
  (раздел DHCP → резервирование / привязка IP к MAC).

  Подробно — README.md. Arduino IDE: плата «NodeMCU 1.0 (ESP-12E Module)», только ядро esp8266.
*/
#include <ESP8266WiFi.h>
#include <ESP8266WebServer.h>
#include <ESP8266mDNS.h>
#include <WiFiUdp.h>
#include <EEPROM.h>
#include <time.h>
#include <lwip/etharp.h>
#include <lwip/netif.h>

// ---------- настройки ----------
const char* WIFI_SSID = "ИМЯ_СЕТИ";
const char* WIFI_PASS = "ПАРОЛЬ";
const char* HOSTNAME  = "pc-power";          // адрес страницы: http://pc-power.local
const char* WEB_USER  = "admin";             // логин и пароль страницы — поменяйте
const char* WEB_PASS  = "смените-пароль";

const char* PC_MAC    = "00:00:00:00:00:00"; // MAC сетевой карты ПК (getmac /v → строка Ethernet)
const char* PC_IP     = "192.168.1.10";      // постоянный IP ПК; "" — не проверять, включён ли он
const char* PHONE_IP  = "192.168.1.20";      // постоянный IP телефона; "" — автовключение выключено

const int ARRIVE_DELAY_S = 30;               // через сколько секунд после появления телефона включать ПК
const int AWAY_MIN       = 15;               // телефон считается ушедшим, если не отвечал столько минут подряд
const int AUTO_FROM_HOUR = 7;                // автовключение только с 7:00…
const int AUTO_TO_HOUR   = 24;               // …до 24:00 (ночью — нет, даже если телефон переподключился)
const char* TZ_INFO      = "MSK-3";          // часовой пояс (Москва)

#define USE_RELAY          0                 // 1 — подключено реле на кнопку питания (D1)
#define RELAY_ACTIVE_LOW   1                 // у большинства модулей реле включается низким уровнем
#define PIN_RELAY          5                 // D1

const unsigned long PROBE_EVERY_MS = 15000;
const unsigned long BOOT_WAIT_MS   = 120000; // сколько ждать загрузки после Wake-on-LAN, прежде чем нажать реле

ESP8266WebServer server(80);
WiFiUDP udp;

// ---------- журнал событий (для страницы) ----------
String events[10];
int eventCount = 0;

String nowText() {
  time_t t = time(nullptr);
  if (t < 1700000000) return String(millis() / 1000) + " с";   // время ещё не получено из интернета
  struct tm tmv; localtime_r(&t, &tmv);
  char b[20]; strftime(b, sizeof b, "%d.%m %H:%M", &tmv);
  return b;
}

void logEvent(const String& s) {
  for (int i = 9; i > 0; i--) events[i] = events[i - 1];
  events[0] = nowText() + " — " + s;
  if (eventCount < 10) eventCount++;
  Serial.println(events[0]);
}

// ---------- настройка «автовключение» хранится во флеше ----------
bool autoOn = true;
void loadAuto() { EEPROM.begin(4); autoOn = EEPROM.read(0) != 0x00; }   // по умолчанию включено
void saveAuto() { EEPROM.write(0, autoOn ? 0x01 : 0x00); EEPROM.commit(); }

// ---------- ARP: отвечает ли устройство с этим IP ----------
netif* staNetif() {
  for (netif* n = netif_list; n; n = n->next)
    if (netif_is_up(n) && ip4_addr_get_u32(netif_ip4_addr(n)) == (uint32_t)WiFi.localIP()) return n;
  return nullptr;
}

bool arpAlive(const IPAddress& target) {
  netif* n = staNetif();
  if (!n) return false;
  ip4_addr_t ip; ip4_addr_set_u32(&ip, (uint32_t)target);
  etharp_cleanup_netif(n);                   // стираем старые записи, иначе ответ «помнится» 5 минут
  for (int i = 0; i < 3; i++) {
    etharp_request(n, &ip);
    for (int k = 0; k < 10; k++) {           // ждём ответа до 500 мс
      delay(50);
      eth_addr* mac; const ip4_addr_t* found;
      if (etharp_find_addr(n, &ip, &mac, &found) >= 0) return true;
    }
  }
  return false;
}

// ---------- реле ----------
void relayRelease() {
#if RELAY_ACTIVE_LOW
  pinMode(PIN_RELAY, INPUT);                 // «отпущено» = вывод отключён: 3,3 В не всегда гасит оптрон модуля на 5 В
#else
  digitalWrite(PIN_RELAY, LOW); pinMode(PIN_RELAY, OUTPUT);
#endif
}

void pressButton(unsigned long ms) {
  (void)ms;
#if USE_RELAY
  digitalWrite(PIN_RELAY, RELAY_ACTIVE_LOW ? LOW : HIGH);
  pinMode(PIN_RELAY, OUTPUT);
  unsigned long t0 = millis();
  while (millis() - t0 < ms) delay(10);
  relayRelease();
#endif
}

// ---------- Wake-on-LAN ----------
bool parseMac(const char* s, uint8_t mac[6]) {
  int v[6];
  if (sscanf(s, "%x%*c%x%*c%x%*c%x%*c%x%*c%x", &v[0], &v[1], &v[2], &v[3], &v[4], &v[5]) != 6) return false;
  int sum = 0;
  for (int i = 0; i < 6; i++) { mac[i] = (uint8_t)v[i]; sum += v[i]; }
  return sum > 0;
}

bool sendWol() {
  uint8_t mac[6];
  if (!parseMac(PC_MAC, mac)) return false;
  uint8_t pkt[102];
  memset(pkt, 0xFF, 6);
  for (int i = 1; i <= 16; i++) memcpy(pkt + i * 6, mac, 6);
  IPAddress ip = WiFi.localIP(), mask = WiFi.subnetMask(), bcast;
  for (int i = 0; i < 4; i++) bcast[i] = ip[i] | (uint8_t)~mask[i];   // широковещательный адрес своей сети
  for (int n = 0; n < 3; n++) {
    udp.beginPacket(bcast, 9); udp.write(pkt, sizeof pkt); udp.endPacket();
    udp.beginPacket(IPAddress(255, 255, 255, 255), 9); udp.write(pkt, sizeof pkt); udp.endPacket();
    delay(50);
  }
  return true;
}

// ---------- состояние ----------
IPAddress pcIp, phoneIp;
bool hasPcIp = false, hasPhoneIp = false;
int pcOn = -1;                               // 1 включён, 0 выключен, -1 неизвестно
int phoneHome = -1;                          // 1 дома, 0 ушёл, -1 ещё не знаем (после включения платы)
unsigned long phoneLastSeen = 0, lastProbe = 0;
unsigned long wakeAt = 0, relayCheckAt = 0;  // 0 — ничего не запланировано
bool probePhoneNext = true;

bool inAutoHours() {
  time_t t = time(nullptr);
  if (t < 1700000000) return true;           // время неизвестно — не мешаем
  struct tm tmv; localtime_r(&t, &tmv);
  return tmv.tm_hour >= AUTO_FROM_HOUR && tmv.tm_hour < AUTO_TO_HOUR;
}

void wakePc(const char* why) {
  // Wake-on-LAN отправляем всегда: включённому ПК он не мешает, а спящий ПК с «ARP offload» в сетевой карте
  // отвечает на ARP за Windows и выглядел бы включённым.
  bool wasOn = hasPcIp && arpAlive(pcIp);
  bool wol = sendWol();
  logEvent(String(why) + (wol ? ": отправлен Wake-on-LAN" : ": MAC ПК не задан, Wake-on-LAN не отправлен") +
           (wasOn ? " (ПК, похоже, уже включён)" : ""));
  if (wasOn) return;
#if USE_RELAY
  if (!wol) { pressButton(300); logEvent("нажата кнопка питания (реле)"); }
  else if (hasPcIp) relayCheckAt = millis() + BOOT_WAIT_MS;  // не проснулся по сети — нажмём кнопку
#endif
}

void probe() {
  if (probePhoneNext && hasPhoneIp) {
    bool seen = arpAlive(phoneIp);
    unsigned long now = millis();
    if (seen) {
      bool returned = phoneHome == 0;
      if (phoneHome != 1) logEvent(phoneHome == -1 ? "телефон в сети" : "телефон вернулся домой");
      phoneHome = 1;
      phoneLastSeen = now;
      if (returned && autoOn && !wakeAt) {
        if (inAutoHours()) wakeAt = now + ARRIVE_DELAY_S * 1000UL;
        else logEvent("ночное время — ПК не включаю");
      }
    } else if (phoneHome == -1 && now > 5UL * 60000) {
      phoneHome = 0; logEvent("телефона нет в сети");          // после включения платы — ждём 5 минут
    } else if (phoneHome == 1 && now - phoneLastSeen >= AWAY_MIN * 60000UL) {
      phoneHome = 0; logEvent("телефон ушёл из сети");
    }
  } else if (hasPcIp) {
    int was = pcOn;
    pcOn = arpAlive(pcIp) ? 1 : 0;
    if (was != -1 && was != pcOn) logEvent(pcOn ? "ПК включился" : "ПК выключился");
  }
  probePhoneNext = !probePhoneNext;
}

// ---------- страница ----------
bool auth() {
  if (server.authenticate(WEB_USER, WEB_PASS)) return true;
  server.requestAuthentication(BASIC_AUTH, "PC power");
  return false;
}

void page(const String& msg) {
  String h = F("<!doctype html><html lang=ru><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
               "<title>Питание ПК</title><style>body{font-family:sans-serif;max-width:440px;margin:24px auto;padding:0 16px}"
               "button{width:100%;padding:16px;margin:6px 0;font-size:18px;border-radius:10px;border:1px solid #888;background:#f4f4f4}"
               ".on{background:#2e7d32;color:#fff;border:none}.warn{background:#c62828;color:#fff;border:none}"
               ".msg{padding:10px;background:#eef;border-radius:8px}small{color:#666}</style><h2>Питание ПК</h2>");
  h += "<p>ПК: <b>" + String(pcOn == 1 ? "включён" : pcOn == 0 ? "выключен" : "неизвестно") + "</b><br>";
  h += "Телефон: <b>" + String(phoneHome == 1 ? "дома" : phoneHome == 0 ? "не дома" : "проверяю…") + "</b><br>";
  h += "Автовключение при возвращении: <b>" + String(autoOn ? "вкл" : "выкл") + "</b>";
  if (wakeAt) h += "<br>ПК включится через " + String((long)(wakeAt - millis()) / 1000) + " с";
  h += "</p>";
  if (msg.length()) h += "<p class=msg>" + msg + "</p>";
  h += F("<form method=post action=/on><button class=on>Включить</button></form>");
  h += String("<form method=post action=/auto><button>") + (autoOn ? "Выключить автовключение" : "Включить автовключение") + "</button></form>";
#if USE_RELAY
  h += F("<form method=post action=/off onsubmit=\"return confirm('Нажать кнопку питания? Windows выключится или уснёт — как настроено.')\">"
         "<button>Выключить (нажать кнопку)</button></form>"
         "<form method=post action=/force onsubmit=\"return confirm('Принудительно выключить? Несохранённое пропадёт.')\">"
         "<button class=warn>Принудительно выключить (6 с)</button></form>");
#endif
  h += "<h3>События</h3><small>";
  for (int i = 0; i < eventCount; i++) h += events[i] + "<br>";
  h += "<br>Wi-Fi: " + String(WiFi.RSSI()) + " дБм</small>";
  server.send(200, "text/html; charset=utf-8", h);
}

void handleRoot() { if (auth()) page(""); }
void handleOn() {
  if (!auth()) return;
  wakeAt = 0;
  wakePc("кнопка на странице");
  page(events[0]);
}
void handleAuto() {
  if (!auth()) return;
  autoOn = !autoOn; saveAuto(); wakeAt = 0;
  logEvent(autoOn ? "автовключение включено" : "автовключение выключено");
  page("");
}
#if USE_RELAY
void handleOff() { if (!auth()) return; pressButton(300); logEvent("кнопка питания нажата (выключение)"); page(events[0]); }
void handleForce() { if (!auth()) return; pressButton(6000); logEvent("принудительное выключение"); page(events[0]); }
#endif
void handleStatus() {   // для своих скриптов: GET /status
  if (!auth()) return;
  server.send(200, "application/json", String("{\"pc\":") + pcOn + ",\"phone\":" + phoneHome + ",\"auto\":" + (autoOn ? "true" : "false") + "}");
}

void setup() {
  relayRelease();
  Serial.begin(115200);
  loadAuto();
  hasPcIp = PC_IP[0] && pcIp.fromString(PC_IP);
  hasPhoneIp = PHONE_IP[0] && phoneIp.fromString(PHONE_IP);
  WiFi.mode(WIFI_STA);
  WiFi.setSleepMode(WIFI_NONE_SLEEP);        // плата всегда на связи, иначе может пропускать ответы
  WiFi.hostname(HOSTNAME);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("\nWi-Fi");
  for (int i = 0; i < 60 && WiFi.status() != WL_CONNECTED; i++) { delay(500); Serial.print("."); }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("Готово: http://"); Serial.print(WiFi.localIP()); Serial.print("  или  http://"); Serial.print(HOSTNAME); Serial.println(".local");
  } else {
    Serial.println("Нет Wi-Fi — проверьте WIFI_SSID и WIFI_PASS (сеть 2,4 ГГц). Буду пробовать дальше.");
  }
  configTime(TZ_INFO, "pool.ntp.org", "time.google.com");
  if (MDNS.begin(HOSTNAME)) MDNS.addService("http", "tcp", 80);
  server.on("/", HTTP_GET, handleRoot);
  server.on("/on", HTTP_POST, handleOn);
  server.on("/auto", HTTP_POST, handleAuto);
#if USE_RELAY
  server.on("/off", HTTP_POST, handleOff);
  server.on("/force", HTTP_POST, handleForce);
#endif
  server.on("/status", HTTP_GET, handleStatus);
  server.begin();
  logEvent("плата запущена");
  if (!hasPhoneIp) logEvent("PHONE_IP не задан — автовключение не работает");
}

void loop() {
  server.handleClient();
  MDNS.update();
  if (WiFi.status() != WL_CONNECTED) return;
  unsigned long now = millis();
  if (now - lastProbe >= PROBE_EVERY_MS / 2) { lastProbe = now; probe(); }   // по очереди: телефон, ПК
  if (wakeAt && (long)(now - wakeAt) >= 0) { wakeAt = 0; wakePc("телефон вернулся домой"); }
#if USE_RELAY
  if (relayCheckAt && (long)(now - relayCheckAt) >= 0) {
    relayCheckAt = 0;
    if (!arpAlive(pcIp)) { pressButton(300); logEvent("ПК не проснулся по сети — нажата кнопка питания (реле)"); }
  }
#endif
}
