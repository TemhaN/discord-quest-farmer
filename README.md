<h1 align="center">Discord Quest Farmer</h1>

<p align="center">
  <strong>Автоматический фарм Discord Quests (Orbs, декорации, эффекты профиля) на Linux и Windows.</strong>
</p>

<p align="center">
  <a href="#-быстрый-старт"><strong>Быстрый старт</strong></a> ·
  <a href="#-как-это-работает"><strong>Как это работает</strong></a> ·
  <a href="#-опции-запуска"><strong>Опции</strong></a> ·
  <a href="#-требования"><strong>Требования</strong></a> ·
  <a href="#-дисклеймер"><strong>Дисклеймер</strong></a>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-blue?logo=python"/>
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Linux%20|%20Windows-lightgrey"/>
  <img alt="License" src="https://img.shields.io/badge/License-MIT-green"/>
  <img alt="Author" src="https://img.shields.io/badge/Author-TemhaN-9cf"/>
</p>

---

## ✨ Что умеет

| Возможность | Описание |
|-------------|----------|
| **Автопоиск квестов** | Опрашивает `quests/@me`, фильтрует только активные `PLAY_ON_DESKTOP` с наградой **Orbs**. |
| **Автосопоставление exe** | Берёт `application.id` квеста → находит `win32` executable в публичном `applications/detectable`. |
| **Автозапись (Enroll)** | Если по квесту не подписан — сам делает `POST /quests/{id}/enroll`. |
| **Фейковый процесс** | **Linux:** копия `/usr/bin/sleep` под именем exe.<br>**Windows:** копия `pythonw.exe` + тихий таймер рядом. |
| **Красивый вывод** | Живой прогресс-бар фарма в реальном времени, дедлайны в твоём часовом поясе, цветные статусы участия. |
| **Интерактивный выбор** | Номер квеста → фармить один; Enter → все по очереди; `q` → выход. |
| **Кроссплатформа** | Один и тот же `start.py` работает на Linux и Windows. |

---

## 🚀 Быстрый старт

```bash
# 1. Клонируй
git clone https://github.com/TemhaN/discord-quest-farmer.git
cd discord-quest-farmer

# 2. Запусти
python3 start.py     # Linux / macOS
py start.py          # Windows (py-лаунчер)
python start.py      # Windows (Python в PATH)
```

> **Важно:** Discord должен быть запущен и ты должен быть залогинен. Токен извлекается из локального хранилища клиента (`leveldb`), никуда не отправляется, кроме `discord.com`.

---

## 🖥 Пример работы

```text
  🎮  DISCORD ORBS — АВТО-ФАРМ КВЕСТОВ
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Аккаунт: .temhan

  Найдено квестов: 9  — каждый по ~15 минут, награда в Orbs

   1.  Zenless Zone Zero Ver.3.4
      Zenless Zone Zero   ░░░░░░░░░░░░░░░░  0/15 мин · ~15 мин
      Награда: 700 Orbs   · до 17 декабря, 06:00   · ○ ещё не участвуешь — подпишу сам

   2.  Fortnite Infinite
      Fortnite   ████████░░░░░░░░  7/15 мин · осталось ~8 мин
      Награда: 700 Orbs   · до 14 декабря, 06:00   · ✓ уже участвуешь

   3.  Petit Planet Official Launch
      Petit Planet   ░░░░░░░░░░░░░░░░  0/15 мин · ~15 мин
      Награда: 700 Orbs   · до 1 января, 06:00   · ○ ещё не участвуешь — подпишу сам
      ...

  Пропущено: Marathon Open Play Week — для них Discord не отдаёт данные игры.
```

Введи номер → скрипт подделает процесс игры и тикает таймер. После — забери награду в Discord → **Задания**.

---

## 🛠 Как это работает (под капотом)

1. **Токен** — читается из `Local Storage/leveldb` сессии клиента. Скрипт сам ищет её по стандартным путям всех ОС: Windows — `%APPDATA%`/`%LOCALAPPDATA%`, все профили `C:\Users\*\AppData\...` и MSIX-пакеты (`Packages\*\LocalCache\Roaming\`); Linux — `$XDG_CONFIG_HOME`/`~/.config`, Flatpak (`~/.var/app/*/config/`) и Snap (`~/snap/*/current/.config/`); macOS — `~/Library/Application Support/`. Проверяются официальный Discord, Canary/PTB, Vesktop, Equicord, WebCord, Goofcord, ArmCord, браузерные профили (Chrome/Chromium/Brave/Edge — веб-сессия) и generic-скан: любая подпапка конфига с `Local Storage/leveldb` внутри (ловит кастомных Electron-клиентов). Для произвольных portable/`--user-data-dir` установок гарантии нет — путь можно указать вручную: `--discord-path <папка>` / `DISCORD_PATH=<папка>` / `DISCORD_TOKEN=...`. Никаких логинов/паролей.
2. **Квесты** — `GET /quests/@me` → фильтруем `PLAY_ON_DESKTOP`, не истёкшие, не выполненные, с Orbs-наградой.
3. **Игры** — для каждого квеста берём `application.id` задачи, качаем публичный список `GET /applications/detectable` (13 MB JSON), ищем `executables[].os == "win32"`, отсеиваем лаунчеры/EAC/BE. Берём первый подходящий exe.
4. **Enroll** — если `userStatus.enrolled_at` пуст — `POST /quests/{id}/enroll`.
5. **Фейк-процесс**:
   - Linux: копия `/usr/bin/sleep` переименовывается в exe игры и запускается с аргументом — числом секунд.
   - Windows: копия `pythonw.exe` переименовывается в exe игры и запускается как `pythonw -c "import time; time.sleep(N)"` — тихий фоновый таймер без окон.
   - В диспетчере задач процесс выглядит как запущенная игра.
6. Discord на обеих ОС видит процесс по имени и засчитывает минуты квеста.

---

## ⚙️ Опции запуска

| Команда | Действие |
|---------|----------|
| `python3 start.py` | Интерактивный режим: список → выбор квеста (кроссплатформенно). |
| `python3 start.py --list` | Только показать список квестов, ничего не запускать. |
| `python3 start.py --all` | Пройти все найденные квесты подряд без вопросов. |
| `py start.py --pick` | Без токена: публичный список detectable-игр Discord → выбор по поиску/номеру → фарм выбранной игры (квест прими сам в Discord). На Windows это поведение по умолчанию; токен-авторежим остался только на Linux. |
| `python3 start.py --auto-pick` | **Без токена, полная автоматизация**: скрипт сам заходит на публичный список Discord, берёт первую доступную игру и фармит её процессом по умолчанию 15 минут. Подходит для быстрого старта без выбора. |
| `python start.py --discord-path "C:\Users\<username>\AppData\Local\Discord"` | Указать папку Discord вручную (или через `DISCORD_PATH`). Без этого Discord ищется сам во всех стандартных местах (см. «Как это работает»). |

На Windows замени `python3` на `py` или `python`.

---

## 📋 Требования

| Платформа | Что нужно |
|-----------|-----------|
| **Linux** | Python 3.10+, `/usr/bin/sleep` (есть везде), официальный Discord / Vesktop / Equicord. |
| **Windows** | Python 3.10+ (с официального python.org, галочка **Add to PATH**), официальный Discord. |

Никаких `pip install`, Wine, Proton, виртуалок или бинарников из интернета.

---

## 📁 Структура проекта

```
discord-quest-farmer/
├── start.py       # единственный исполняемый файл
├── README.md      # этот файл
├── LICENSE        # MIT
└── .gitignore
```

Фейковые процессы создаются в `~/Games/Fake_Quests/<Игра>/` (на Windows — `%USERPROFILE%\Games\Fake_Quests`) — можно удалить после фарма.

---

## ⚠️ Дисклеймер

> **Для образовательных целей.** Используй на свой страх и риск.
>
> Этот инструмент имитирует активность игры в Discord путём подмены имени процесса.
> Discord может считать это нарушением Terms of Service.
> Автор (TemhaN) не несёт ответственности за возможные ограничения аккаунта.

---

## 📜 Лицензия

MIT — делай что хочешь, оставь имя автора.

---

## 👤 Автор

**TemhaN**  
GitHub: [@TemhaN](https://github.com/TemhaN)

<p align="center">
  <sub>Сделано с ❤️ для фарма Orbs без скачивания 100 ГБ игр.</sub>
</p>