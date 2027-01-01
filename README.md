# hyprland-use

Навык для AI-ассистентов (Мультитул и совместимых), который управляет рабочим столом **Hyprland на Wayland без X11**: окнами, рабочими столами, скриншотами, фокусом, вводом текста и клавиш, кликами, прокруткой и буфером обмена.

Все действия выполняет один CLI-скрипт `scripts/hypr_use.py`. Он печатает JSON в stdout и завершается с ненулевым кодом при ошибке (ошибка — JSON в stderr).

## Состав репозитория

- `SKILL.md` — описание навыка для AI-ассистента: когда применять, порядок работы и ограничения.
- `scripts/hypr_use.py` — CLI-обёртка над `hyprctl`, `grim`, `wtype`, `wl-clipboard` и `/dev/uinput`.
- `LICENSE` — MIT.

## Требования

- Активный сеанс **Hyprland** (Wayland), переменная `HYPRLAND_INSTANCE_SIGNATURE` задана. Проверено на Ryoku/Hyprland.
- `hyprctl` в `PATH`.
- `grim` — скриншоты.
- `wtype` — ввод текста и клавиш.
- `wl-clipboard` (`wl-copy`, `wl-paste`) — буфер обмена.
- Python 3.10+ (используется `from __future__ import annotations`; внешние зависимости не требуются).
- Доступ на запись к `/dev/uinput` для кликов и прокрутки (членство в группе `input` или ACL; либо используйте `ydotool` как альтернативу мыши, если настроите его самостоятельно).
- Опционально: Python Pillow (`PIL`) — определяет размер скриншота и включает уменьшенную копию `--max-width`.

## Установка

Склонируйте репозиторий и скопируйте файлы навыка в каталог навыков Мультитула:

```bash
git clone https://github.com/ck3drz/hyprland-use.git
mkdir -p ~/.config/gigatool/skills/hyprland-use/scripts
cp hyprland-use/SKILL.md ~/.config/gigatool/skills/hyprland-use/
cp hyprland-use/scripts/hypr_use.py ~/.config/gigatool/skills/hyprland-use/scripts/
chmod +x ~/.config/gigatool/skills/hyprland-use/scripts/hypr_use.py
```

Перезапустите Мультитул, чтобы навык появился в списке. Проверка:

```bash
python3 ~/.config/gigatool/skills/hyprland-use/scripts/hypr_use.py state
```

## Использование

```bash
hypr_use.py state
hypr_use.py windows
hypr_use.py windows --query firefox
hypr_use.py monitors
hypr_use.py workspaces

# Скриншоты (PNG; по умолчанию в /tmp/gigatool/hypr-use/)
hypr_use.py screenshot
hypr_use.py screenshot --window active
hypr_use.py screenshot --window firefox
hypr_use.py screenshot --region "100,50 800x600"
hypr_use.py screenshot --out ~/shot.png --max-width 1280

# Окна и рабочие столы
hypr_use.py focus firefox
hypr_use.py focus 0x55dd40a0f7d0
hypr_use.py workspace 2
hypr_use.py launch kitty
hypr_use.py launch firefox https://example.com
hypr_use.py close firefox
hypr_use.py close

# Ввод и буфер обмена
hypr_use.py type "привет"
printf '%s' "$text" | hypr_use.py type
hypr_use.py key Return
hypr_use.py key ctrl+l
hypr_use.py key alt+Tab
hypr_use.py clipboard get
hypr_use.py clipboard set "текст"

# Мышь
hypr_use.py move 640 360
hypr_use.py click --at 640 360
hypr_use.py click --button right --at 640 360
hypr_use.py click --count 2 --at 640 360
hypr_use.py scroll -3 --at 800 500
```

Координаты для `screenshot --region`, `move`, `--at` и `--window` — **глобальные координаты всего рабочего стола**. Для кликов берите координаты с полного скриншота экрана (`hypr_use.py screenshot`), а не с уменьшенного изображения.

## Как это работает

- Окна, мониторы, рабочие столы, курсор и активное окно — через `hyprctl` (JSON-режим).
- Скриншоты — через `grim`; можно снять весь экран, конкретное окно или область.
- Ввод текста и клавиш — через `wtype` в **активно сфокусированное окно**.
- Буфер обмена — через `wl-copy` / `wl-paste`.
- Клики и прокрутка — через виртуальное устройство `/dev/uinput`; перемещение курсора — через `hyprctl dispatch` и Lua-команду `hl.dsp.cursor.move`.

## Ограничения и безопасность

- На Wayland нет общего дерева доступности: опирайтесь на скриншоты, `windows` и координаты; после `focus` проверяйте `state`.
- XWayland-окна могут некорректно принимать синтетический ввод — проверяйте результат скриншотом.
- `type` и `key` вводят в активное окно. Не перехватывайте фокус без необходимости и **не вводите пароли/секреты** через `type`: они попадут в журнал действий. Для секретов попросите пользователя ввести их самостоятельно.
- `click`/`scroll` создают виртуальную мышь примерно за 0,5 с на вызов; не запускайте несколько действий с мышью параллельно.
- Для обычных браузерных страниц используйте встроенные `browser`/`browser_code`, а не клики по координатам: этот навык — для нативных окон и рабочего стола.
- Не используйте `launch` для интерактивных команд, требующих пароля/`sudo`.
- Если пользователь просит «стоп»/«остановись» — прекратите действия и не возобновляйте их без новой просьбы.

## Лицензия

MIT — см. `LICENSE`.
