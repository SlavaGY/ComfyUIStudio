"""
i18n.py
=======
Переключение языка интерфейса лаунчера (RU/EN) — по образцу
app/i18n.py из PromptVault, но без QTranslator/.ts/.qm: исходные
строки в этом приложении и так на русском (а не на английском, как в
PromptVault), поэтому переводом здесь считается словарь ru -> en,
применяемый вручную через tr().

Как и тема (см. shared_theme.py), язык — общий на весь комплект
ComfyUI Studio: хранится в %APPDATA%\\ComfyUIStudio\\language.json
(shared_language.py) и синхронизируется живьём между уже запущенными
приложениями через QFileSystemWatcher.

Языковой переключатель есть только в лаунчере (см. README —
"общее окно настроек для всего комплекта"): PromptConfigEditor и
PromptVault сами язык не выбирают, только применяют то, что выбрано
здесь.

Область покрытия перевода (сознательно ограничена, см. README):
основной "хром" интерфейса — экран настроек, окно браузера ComfyUI,
меню трея. Живая телеметрия (CPU/RAM/GPU-чипы, подсказка трея) и
сообщения в лог-панели пока остаются на русском — их перевод стоит
меньше, чем перевод основных элементов управления, и отложен на потом.
"""
from .i18n_base import DictLocalizationManager

AVAILABLE_LANGUAGES = {
    "Русский": "ru",
    "English": "en",
}

DEFAULT_LANGUAGE = "ru"

# ru -> en, только для строк, реально обёрнутых в tr() ниже по коду
TRANSLATIONS = {
    "en": {
        "CLI lms (необязательно):": "lms CLI (optional):",
        "Порт сервера LM Studio:": "LM Studio server port:",
        "Порт интерфейса Studio:": "Studio interface port:",
        "API-токен LM Studio (если включён):": "LM Studio API token (if enabled):",
        "Автоматически запускать локальный сервер LM Studio": "Automatically start the local LM Studio server",
        "«LM Studio» открывает чат Studio. «LM Studio (оригинал)» сохраняет родной интерфейс. История этих приложений хранится отдельно.": "LM Studio opens the Studio chat. LM Studio (original) keeps the native interface. The two applications store their conversations separately.",
        "Запуск интерфейса LM Studio…": "Starting the LM Studio interface…",
        "Приложение LM Studio неожиданно завершилось. Подробности — в журнале Studio.": "The LM Studio application exited unexpectedly. See the Studio log for details.",
        "Не удалось дождаться интерфейса LM Studio.": "Timed out waiting for the LM Studio interface.",
        "Вернуться к настройкам, не останавливая LM Studio": "Return to settings without stopping LM Studio",
        "Остановить приложение LM Studio": "Stop the LM Studio application",
        "LM Studio (оригинал)": "LM Studio (original)",
        "Оригинальное окно LM Studio открывается внутри Studio. Для завершения работы используйте кнопку «Остановить». При выходе из Studio LM Studio также останавливается.": "The original LM Studio window opens inside Studio. Use Stop to shut it down. Exiting Studio also stops LM Studio.",
        "Для запуска выберите «LM Studio (оригинал)» в списке рядом с кнопкой «Запустить» на главном экране.": "To launch, select 'LM Studio (original)' next to the Launch button on the home screen.",
        "Исполняемый файл LM Studio:": "LM Studio executable:",
        "Исполняемый файл LM Studio": "LM Studio executable",
        "Укажите путь к LM Studio.exe в настройках LM Studio.": "Set the path to LM Studio.exe in LM Studio settings.",
        "Файл LM Studio не найден. Проверьте путь в настройках LM Studio.": "LM Studio file not found. Check the path in LM Studio settings.",
        "Выберите исполняемый файл LM Studio.exe.": "Select the LM Studio.exe executable.",
        "Не удалось запустить LM Studio: {}": "Failed to launch LM Studio: {}",
        "Запуск LM Studio, ожидание окна...": "Starting LM Studio, waiting for its window...",
        "LM Studio запущен": "LM Studio is running",
        "Не удалось открыть окно LM Studio: {}": "Could not open the LM Studio window: {}",
        "Не удалось дождаться окна LM Studio.": "Timed out waiting for the LM Studio window.",
        "Окно LM Studio закрыто.": "The LM Studio window was closed.",
        "Не удалось остановить LM Studio.": "Could not stop LM Studio.",
        "Встраивание LM Studio поддерживается только в Windows.": "Embedding LM Studio is supported only on Windows.",
        "Загрузка интерфейса...": "Loading interface...",
        "Загрузка…": "Loading…",
        "Не удалось загрузить интерфейс. Повторите загрузку страницы.": (
            "Could not load the interface. Reload the page."
        ),
        "Журнал процессов": "Process log",
        "Запущенные подприложения": "Running apps",
        "Подприложение уже остановлено.": "This app has already stopped.",
        "Тема оформления:": "Theme:",
        "Палитра классического интерфейса": "Classic interface palette",
        "Интерфейс Studio:": "Studio interface:",
        "Анимации новых интерфейсов": "Animations in modern interfaces",
        "Классический (Legacy)": "Classic (Legacy)",
        "Город под стеклом": "Glass City",
        "Чёрный терминал": "Black Terminal",
        "Терминал Studio": "Studio Terminal",
        "Рабочая станция": "Workstation",
        "Запуск инструмента": "Starting the tool",
        "ComfyUI на связи": "ComfyUI connected",
        "Состояние ПК": "PC status",
        "Монитор ПК": "PC monitor",
        "История очереди": "Queue history",
        "Видеокарта": "Graphics card",
        "Нагрузка GPU": "GPU load",
        "Температура GPU": "GPU temperature",
        "Выполняется": "Running",
        "Ожидает": "Pending",
        "Готово за сессию": "Completed this session",
        "Осталось (ETA)": "Time remaining (ETA)",
        "Шаги": "Steps",
        "Шаги ComfyUI": "ComfyUI steps",
        "Очередь ComfyUI": "ComfyUI queue",
        "Источник": "Source",
        "Состояние": "Status",
        "Позиция": "Position",
        "Прогресс": "Progress",
        "Оценка времени": "Estimated time",
        "ID задания": "Job ID",
        "Открыть задание": "Open job",
        "Профили запуска ComfyUI": "ComfyUI launch profiles",
        "Управление профилями": "Manage profiles",
        "Основной": "Main",
        "Из текущих настроек": "Create from current settings",
        "Копировать профиль": "Copy profile",
        "Переименовать профиль": "Rename profile",
        "Удалить профиль": "Delete profile",
        "Новый профиль": "New profile",
        "Имя профиля": "Profile name",
        "Профиль с таким именем уже существует.": "A profile with this name already exists.",
        "Применить профиль": "Apply profile",
        "Выберите профиль на замену": "Choose a replacement profile",
        "Профиль применится при следующем запуске ComfyUI.": "The profile will apply the next time ComfyUI starts.",
        "Скрипт: {} → {}\nАргументы: {} → {}": "Script: {} → {}\nArguments: {} → {}",
        "Скрипт профиля отсутствует в папке ComfyUI.": "The profile's script is missing from the ComfyUI folder.",
        "Выберите один режим использования памяти или CPU.": "Choose one memory mode or CPU mode.",
        "Для выбранного аргумента требуется значение.": "The selected argument requires a value.",
        "Укажите объём резерва VRAM в гигабайтах.": "Enter the VRAM reserve in gigabytes.",
        "Передача изображения": "Transfer image",
        "Результат недоступен для этого задания.": "The result is unavailable for this job.",
        "Не удалось передать изображение.": "Could not transfer the image.",
        "Не удалось открыть сохранённую запись в PromptVault.": "Could not open the saved entry in PromptVault.",
        "Не удалось открыть IEditor.": "Could not open IEditor.",
        "Убрать из очереди": "Remove from queue",
        "Отменить задание": "Cancel job",
        "Не удалось отменить задание. Проверьте его состояние.": "Could not cancel the job. Check its state.",
        "Заданий в очереди нет.": "The queue is empty.",
        "Связь с ComfyUI прервана. Последнее обновление в {}.": "Connection to ComfyUI lost. Last updated at {}.",
        "Нет связи с ComfyUI.": "ComfyUI is disconnected.",
        "Источник неизвестен": "Unknown source",
        "Отменено": "Cancelled",
        "Неизвестный статус": "Unknown status",
        "Не удалось открыть инструмент для этого задания.": "Could not open the tool for this job.",
        "Задание уже вышло из очереди.": "This job has left the queue.",
        "Язык интерфейса:": "Language:",
        "Синхронизировать тему ComfyUI с темой приложения (ближайший встроенный вариант)": (
            "Sync ComfyUI's own theme with the app theme (closest built-in match)"
        ),
        (
            "Синхронизирует встроенную палитру ComfyUI (Comfy.ColorPalette) с "
            "темой приложения — вживую, пока ComfyUI уже открыт, и при "
            "следующем запуске. Не идентично Qt-теме — у ComfyUI своя "
            "цветовая система узлов."
        ): (
            "Syncs ComfyUI's built-in palette (Comfy.ColorPalette) with the app "
            "theme — live, while ComfyUI is already open, and on the next "
            "launch. Not identical to the Qt theme — ComfyUI has its own node "
            "color system."
        ),
        "Папка ComfyUI_windows_portable:": "ComfyUI_windows_portable folder:",
        "Аргументы запуска ComfyUI": "ComfyUI launch arguments",
        "Аргументы запуска ComfyUI...": "ComfyUI launch arguments...",
        "Дополнительные аргументы командной строки": "Additional command-line arguments",
        "Закрыть": "Close",
        (
            "Слушать на всех сетевых интерфейсах — ComfyUI станет доступен "
            "с других устройств в локальной сети. Поле необязательно: IP "
            "для прослушивания (по умолчанию — все интерфейсы)."
        ): (
            "Listen on all network interfaces — ComfyUI becomes reachable "
            "from other devices on your local network. The field is optional: "
            "the IP to listen on (defaults to all interfaces)."
        ),
        "Считать только на CPU, без GPU (медленно, но работает без видеокарты).": (
            "Compute on CPU only, no GPU (slow, but works without a graphics card)."
        ),
        "Меньше VRAM ценой части скорости — для видеокарт с небольшим объёмом VRAM.": (
            "Use less VRAM at some cost to speed — for GPUs with a small amount of VRAM."
        ),
        "Минимум VRAM — для видеокарт с очень малым объёмом VRAM (если --lowvram не помогает).": (
            "Minimal VRAM usage — for GPUs with very little VRAM (if --lowvram isn't enough)."
        ),
        "Держать модели в VRAM постоянно — для видеокарт с большим запасом VRAM.": (
            "Keep models loaded in VRAM at all times — for GPUs with plenty of VRAM."
        ),
        (
            "Держать вообще всё, включая текстовые энкодеры, в VRAM — для "
            "видеокарт с очень большим запасом VRAM."
        ): (
            "Keep absolutely everything, including text encoders, in VRAM — "
            "for GPUs with a very large amount of VRAM."
        ),
        "Зарезервировать под другие программы указанный объём VRAM, в гигабайтах.": (
            "Reserve this much VRAM (in GB) for other applications."
        ),
        "Отключить оптимизацию xFormers (если из-за неё возникают ошибки или чёрные изображения).": (
            "Disable the xFormers optimization (if it's causing errors or black images)."
        ),
        "Способ показа превью во время генерации: none, auto, latent2rgb или taesd.": (
            "Preview method used during generation: none, auto, latent2rgb, or taesd."
        ),
        (
            "Загрузить дополнительный файл extra_model_paths.yaml с путями "
            "к моделям/LoRA и т.п., лежащим вне папки ComfyUI."
        ): (
            "Load an additional extra_model_paths.yaml file with paths to "
            "models/LoRAs/etc. that live outside the ComfyUI folder."
        ),
        "Обзор...": "Browse...",
        "Скрипт запуска:": "Launch script:",
        "Порт:": "Port:",
        "Не давать ComfyUI открывать системный браузер при старте": (
            "Don't let ComfyUI open the system browser on startup"
        ),
        "Другие инструменты": "Other tools",
        "Запустить": "Launch",
        "Отмена": "Cancel",
        "Открыть папку с логами": "Open logs folder",
        "Очистить": "Clear",
        "ComfyUI уже запущен": "ComfyUI is already running",
        "Остановить": "Stop",
        "\u2190 Настройки": "\u2190 Settings",
        "← В лаунчер": "← Back to launcher",
        "В лаунчер": "Launcher",
        "Закрыть вкладку": "Close tab",
        "Не удалось сохранить черновик IEditor. Повторите сохранение перед закрытием.": (
            "Could not save the IEditor draft. Try saving again before closing."
        ),
        "Вернуться в лаунчер. ComfyUI продолжит работу.": (
            "Back to the launcher. ComfyUI will keep running."
        ),
        "\u23F9 Остановить": "\u23F9 Stop",
        "Остановить процесс ComfyUI": "Stop the ComfyUI process",
        "Показать окно": "Show window",
        "Остановить ComfyUI": "Stop ComfyUI",
        "Остановить общий сервер ComfyUI и зависимые приложения?": (
            "Stop the shared ComfyUI server and its apps?"
        ),
        "Перезапустить Studio": "Restart Studio",
        "Выйти из Studio": "Quit Studio",
        "Перезапустить Studio?": "Restart Studio?",
        "Выйти из Studio?": "Quit Studio?",
        "Будут остановлены {}.": "The following services will stop: {}.",
        "Подключённый сервер ComfyUI продолжит работу.": "The connected ComfyUI server will keep running.",
        "{} (запущен через Remote)": "{} (started through Remote)",
        "Не удалось завершить работу Studio": "Studio could not quit",
        "Остались запущенные процессы — {}.": "These processes are still running: {}.",
        "Не удалось определить, какие процессы Studio запущены.": "Could not identify the running Studio processes.",
        "Повторить": "Retry",
        "Вернуться в лаунчер": "Return to launcher",
        "Не удалось остановить Ultimate RVC.": "Could not stop Ultimate RVC.",
        "Остановить ComfyUI и перезапустить Studio?": "Stop ComfyUI and restart Studio?",
        "Остановить ComfyUI и выйти из Studio?": "Stop ComfyUI and quit Studio?",
        "Не удалось получить состояние очереди ComfyUI.": "Could not get the ComfyUI queue status.",
        "Выполняемые задания — {}. Ожидающие задания — {}. "
        "Остановка прервёт выполнение и очистит очередь.": (
            "Running jobs — {}. Pending jobs — {}. Stopping ComfyUI will interrupt active jobs and clear the queue."
        ),
        "Выход": "Quit",
        "Выбрать папку ComfyUI Portable": "Select ComfyUI Portable folder",
        "Выберите папку ComfyUI_windows_portable": "Select the ComfyUI_windows_portable folder",
        "Найдено: {}": "Found: {}",
        "Готово — откроется в этом же приложении.": "Ready — opens in this same app.",
        "{} открыт.": "{} opened.",
        "{} запущен в отдельном процессе.": "{} launched in a separate process.",
        "Запуск ComfyUI, ожидание сервера... ({}с)": "Launching ComfyUI, waiting for the server... ({}s)",
        "Процесс ComfyUI неожиданно завершился (код выхода: {}). Подробности — в логе ниже.": (
            "The ComfyUI process exited unexpectedly (exit code: {}). See the log below for details."
        ),
        "ComfyUI не поднялся за {} секунд.": "ComfyUI didn't start within {} seconds.",
        "Запуск отменён.": "Launch cancelled.",
        "н/д": "n/a",
        "ГБ": "GB",
        "Указанная папка не существует": "The specified folder doesn't exist",
        "Не найден python_embeded\\python.exe — это не похоже на ComfyUI portable": (
            "python_embeded\\python.exe not found — this doesn't look like ComfyUI portable"
        ),
        "Не найден ComfyUI\\main.py": "ComfyUI\\main.py not found",
        "В папке не найдено ни одного run_*.bat": "No run_*.bat found in the folder",
        "Выберите скрипт запуска": "Choose a launch script",
        "Не удалось подготовить скрипт запуска: {}": "Failed to prepare the launch script: {}",
        "Очередь": "Queue",
        "Готово": "Done",
        "ComfyUI не запущен": "ComfyUI is not running",
        "оценка...": "estimating...",
        "< 1 с": "< 1 s",
        "мин": "min",
        "с": "s",

        # -- Этап 4 дорожной карты рефакторинга ("Единое дерево
        # настроек") -- comfyui_studio/launcher/ui/settings/*.py,
        # AppSettingsDialog и переработанный SettingsPage. Изначально
        # эти страницы по ошибке использовали английский текст как
        # исходный (см. историю правок) -- из-за чего при русском языке
        # интерфейса (ниже нет обратного en -> ru словаря) весь раздел
        # показывался бы по-английски вне зависимости от выбранного
        # языка. Ключ "Настройки...", в частности, был тем самым
        # отсутствующим переводом, из-за которого при переключении на
        # английский кнопка "Настройки..." оставалась на русском.
        "Настройки...": "Settings...",
        "Настройки ComfyUI Studio": "ComfyUI Studio Settings",
        "Общие": "General",
        "Дополнительно": "Advanced",

        # General -> Appearance/Startup/Updates
        "Оформление и язык": "Appearance & language",
        "Автозапуск": "Startup",
        "Запускать ComfyUI Studio при старте Windows": (
            "Launch ComfyUI Studio when Windows starts"
        ),
        (
            "Добавляет ComfyUI Studio в автозагрузку текущего пользователя "
            "Windows (права администратора не нужны). Сам ComfyUI при этом "
            "автоматически не запускается — только открывается приложение, "
            "как при обычном запуске вручную."
        ): (
            "Adds ComfyUI Studio to your Windows user startup items (no "
            "admin rights required). ComfyUI itself isn't launched "
            "automatically — only the app opens, same as starting it by "
            "hand."
        ),
        "Автозапуск доступен только в Windows.": "Autostart is only available on Windows.",
        "Обновления": "Updates",
        "Текущая версия: {version}": "Current version: {version}",
        "Открыть страницу релизов...": "Open releases page...",
        (
            "Открывает страницу релизов на GitHub в браузере — "
            "автоматической проверки обновлений пока нет, это заготовка "
            "на будущее (см. дорожную карту рефакторинга, этап 4)."
        ): (
            "Opens the GitHub releases page in your browser — there's no "
            "automatic update check yet, this is a placeholder for a "
            "future one (see the refactoring roadmap, stage 4)."
        ),

        # ComfyUI -> Installation/Environment
        "Установка": "Installation",
        "Переменные окружения": "Environment variables",
        (
            "Дополнительные переменные окружения только для процесса "
            "ComfyUI (добавляются поверх обычного окружения — например, "
            "HF_HOME, чтобы перенести кэш HuggingFace, или "
            "CUDA_VISIBLE_DEVICES, чтобы выбрать видеокарту)."
        ): (
            "Extra environment variables for the ComfyUI process only "
            "(added on top of the normal environment — e.g. HF_HOME to "
            "relocate the HuggingFace cache, or CUDA_VISIBLE_DEVICES to "
            "pick a GPU)."
        ),
        "Имя": "Name",
        "Значение": "Value",
        "Добавить переменную": "Add variable",
        "Удалить выбранные": "Remove selected",

        # Prompt Builder -> Folders / Backups (страница перестала быть
        # пустой заготовкой — редактор лишился меню "Файл", выбор папок
        # переехал сюда, см. launcher/ui/settings/prompt_builder_page.py)
        "Папки": "Folders",
        "Папка расширения:": "Extension folder:",
        (
            "Папка с characters.json и prompt_builder_config.json — "
            "Prompt Builder подхватывает файлы из неё автоматически при "
            "следующем открытии."
        ): (
            "The folder with characters.json and prompt_builder_config."
            "json — Prompt Builder picks up files from it automatically "
            "the next time it opens."
        ),
        "Папка с файлами LoRA:": "LoRA files folder:",
        (
            "Список LoRA в редакторе пересканирует эту папку заново при "
            "каждом открытии выпадающего списка — изменение здесь "
            "применяется сразу же, без перезапуска Prompt Builder."
        ): (
            "The editor's LoRA list rescans this folder every time the "
            "dropdown opens — changes here take effect immediately, no "
            "need to restart Prompt Builder."
        ),
        "Выберите папку расширения": "Select the extension folder",
        "Выберите папку с файлами LoRA": "Select the LoRA files folder",
        "Резервные копии": "Backups",
        "Хранить резервных копий (на файл):": "Backups to keep (per file):",
        (
            "Резервная копия (*.bak-ГГГГММДД-ЧЧММСС) создаётся при каждом "
            "сохранении; лишние сверх этого числа удаляются сразу же "
            "(самые старые — первыми). 0 — не хранить резервные копии "
            "вовсе."
        ): (
            "A backup (*.bak-YYYYMMDD-HHMMSS) is created on every save; "
            "extras beyond this number are deleted right away (oldest "
            "first). 0 — don't keep backups at all."
        ),

        # PromptVault -> Database / мост в его собственные настройки
        "База данных": "Database",
        "Расположение:": "Location:",
        (
            "Только для чтения — перенос базы данных пока не "
            "поддерживается (потребовался бы отдельный шаг миграции, см. "
            "дорожную карту рефакторинга). Здесь всегда лежит единая, "
            "общая база PromptVault, независимо от того, какая папка "
            "открыта в PromptVault в данный момент."
        ): (
            "Read-only — relocating the database isn't supported yet "
            "(would need a separate migration step, see the refactoring "
            "roadmap). This is where PromptVault's single, shared "
            "database always lives, regardless of which folder is "
            "currently open in PromptVault."
        ),
        "Открыть папку с файлом": "Open containing folder",
        "Сделать резервную копию": "Back up now",
        "Поиск, производительность и хранение": "Search, performance & storage",
        (
            "Открывает собственное окно настроек PromptVault "
            "(размер страницы ленивой загрузки, автоочистка "
            "миниатюр/логов, горячие клавиши) — без запуска самого "
            "PromptVault целиком."
        ): (
            "Opens PromptVault's own settings window (lazy-loading "
            "page size, thumbnail/log auto-cleanup, hotkeys) — "
            "without launching PromptVault itself."
        ),
        "Открыть настройки PromptVault...": "Open PromptVault settings...",
        "Не удалось открыть настройки PromptVault: {error}": (
            "Couldn't open PromptVault settings: {error}"
        ),
        "Файл базы данных пока не найден: {path}.": "No database file found yet at {path}.",
        "Не удалось сделать резервную копию: {error}": "Backup failed: {error}",
        "Резервная копия сохранена: {path}": "Backup saved to {path}",

        # Advanced -> Logging/Diagnostics/Reset/Application
        "Логирование": "Logging",
        "Уровень логирования консоли:": "Console log level:",
        (
            "Файл лога всегда сохраняет полную детализацию независимо от "
            "этой настройки — она влияет только на то, что выводится в "
            "консоль."
        ): (
            "The log file always keeps full detail regardless of this "
            "setting — it only affects what's printed to the console."
        ),
        "Открыть файл лога": "Open log file",
        "Диагностика": "Diagnostics",
        "Диагностика ComfyUI Studio": "ComfyUI Studio diagnostics",
        "Инструмент": "Tool",
        "Компонент": "Component",
        "Причина": "Reason",
        "Действие": "Action",
        "Проверить всё": "Run all checks",
        "Проверить снова": "Check again",
        "Копировать отчёт": "Copy report",
        "Проверка…": "Checking…",
        "Доступно": "Available",
        "Требует внимания": "Needs attention",
        "Не запущено": "Stopped",
        "Таймаут": "Timed out",
        "Скрипт запуска": "Launch script",
        "Реестр портов": "Port registry",
        "Узлы рабочего процесса": "Workflow nodes",
        "Модели рабочего процесса": "Workflow models",
        "Установка ComfyUI Portable найдена.": "ComfyUI Portable installation found.",
        "Выберите скрипт запуска ComfyUI.": "Choose the ComfyUI launch script.",
        "Скрипт запуска отсутствует или недоступен.": "The launch script is missing or inaccessible.",
        "Выбранный скрипт запуска доступен для чтения.": "The selected launch script can be read.",
        "Несколько служб настроены на один порт: {}.": "Multiple services share a configured port: {}.",
        "В настройках указан некорректный порт.": "The configured port is invalid.",
        "Зарегистрировано работающих служб: {}.": "Running services registered: {}.",
        "Служба отвечает на порту {}.": "The service is responding on port {}.",
        "Порт {} занят, ожидаемая служба не отвечает.": "Port {} is occupied and the expected service does not respond.",
        "Служба недоступна на порту {}.": "The service is unavailable on port {}.",
        "Порт {} свободен.": "Port {} is free.",
        "ComfyUI не вернул список узлов.": "ComfyUI did not return the node list.",
        "Отсутствуют узлы: {}.": "Missing nodes: {}.",
        "Все узлы рабочего процесса доступны.": "All workflow nodes are available.",
        "Не удалось получить список моделей ComfyUI.": "Could not get the ComfyUI model list.",
        "Отсутствуют модели: {}.": "Missing models: {}.",
        "Все модели рабочего процесса доступны.": "All workflow models are available.",
        "модель диффузии": "diffusion model",
        "кодировщик текста": "text encoder",
        "чекпойнт": "checkpoint",
        "Проверка превысила допустимое время.": "The check exceeded its time limit.",
        "Не удалось завершить проверку.": "Could not complete the check.",
        "Открыть папку моделей": "Open models folder",
        "Настройки ComfyUI": "ComfyUI settings",
        "Папка моделей недоступна.": "The models folder is unavailable.",
        "Сброс": "Reset",
        (
            "Сбрасывает только настройки лаунчера ComfyUI (путь установки, "
            "порт, аргументы запуска, переменные окружения, тему, язык). "
            "Prompt Builder и PromptVault сохраняют свои настройки — это "
            "их не затрагивает."
        ): (
            "Resets ComfyUI Launcher settings only (installation path, "
            "port, launch arguments, environment variables, theme, "
            "language). Prompt Builder and PromptVault keep their own "
            "settings — this doesn't touch them."
        ),
        "Сбросить настройки лаунчера к значениям по умолчанию": (
            "Reset launcher settings to defaults"
        ),
        "Сброс настроек лаунчера": "Reset launcher settings",
        (
            "Это сбросит папку установки ComfyUI, порт, аргументы "
            "запуска, переменные окружения, тему и язык к значениям по "
            "умолчанию. Действие необратимо. Продолжить?"
        ): (
            "This resets the ComfyUI installation path, port, launch "
            "arguments, environment variables, theme and language back "
            "to defaults. This cannot be undone. Continue?"
        ),
        (
            "Настройки лаунчера сброшены. Перезапустите ComfyUI Studio, "
            "чтобы изменения вступили в силу полностью."
        ): (
            "Launcher settings have been reset. Restart ComfyUI Studio "
            "for the change to fully take effect."
        ),
        "Приложение": "Application",
        (
            "Закрывает или перезапускает весь комплект ComfyUI Studio "
            "целиком — лаунчер и открытые окна остальных инструментов. "
            "Если ComfyUI запущен, он будет корректно остановлен перед "
            "выходом/перезапуском."
        ): (
            "Closes or restarts all of ComfyUI Studio — the launcher and "
            "any open windows of the other tools. If ComfyUI is running, "
            "it will be stopped cleanly before quitting/restarting."
        ),
        "🔄 Перезапустить ComfyUI Studio": "🔄 Restart ComfyUI Studio",
        "⏻ Закрыть ComfyUI Studio": "⏻ Quit ComfyUI Studio",
        "Перезапуск ComfyUI Studio": "Restart ComfyUI Studio",
        (
            "Перезапустить ComfyUI Studio целиком сейчас? Если ComfyUI "
            "запущен, он будет остановлен."
        ): "Restart all of ComfyUI Studio now? If ComfyUI is running, it will be stopped.",
        "Закрытие ComfyUI Studio": "Quit ComfyUI Studio",
        (
            "Закрыть ComfyUI Studio целиком сейчас? Если ComfyUI запущен, "
            "он будет остановлен."
        ): "Quit all of ComfyUI Studio now? If ComfyUI is running, it will be stopped.",

        # -- Интерфейс: imagine-app как вариант запуска ComfyUI --------
        "Интерфейс": "Interface",
        (
            "Чем открыть ComfyUI после запуска: его собственным веб-"
            "интерфейсом (как раньше) или Imagine — карточным "
            "генератором поверх того же ComfyUI, запущенного этим же "
            "лаунчером."
        ): (
            "What to open ComfyUI with after launch: its own web "
            "interface (as before), or Imagine — a card-based generator "
            "on top of the same ComfyUI, started by this same launcher."
        ),
        "ComfyUI": "ComfyUI",
        "Imagine": "Imagine",
        "Порт Imagine:": "Imagine port:",
        "Imagine Pony": "Imagine Pony",
        "Порт Imagine Pony:": "Imagine Pony port:",
        "IEditor": "IEditor",
        "Порт IEditor:": "IEditor port:",
        "Исходники IEditor:": "IEditor sources:",
        "По умолчанию — папка данных IEditor": "Default: IEditor data folder",
        "Выберите папку для исходников IEditor": "Choose the IEditor source folder",
        "Общая папка для исходников с компьютера и Remote. Одинаковые файлы сохраняются один раз. Новая папка применяется к новым файлам; прежние остаются на своих местах.": "Shared source folder for desktop and Remote. Identical files are saved once. A new folder applies to new files; existing files stay in their original locations.",
        "Запуск IEditor, ожидание сервера...": "Starting IEditor, waiting for the server...",
        "Запуск IEditor, ожидание сервера... ({}с)": "Starting IEditor, waiting for the server... ({}s)",
        "Не удалось запустить IEditor: {}": "Failed to start IEditor: {}",
        "IEditor не поднялся за {} секунд.": "IEditor did not come up within {} seconds.",
        "Процесс IEditor неожиданно завершился (код выхода: {}). Подробности — в лог-файле: {}": "The IEditor process exited unexpectedly (exit code: {}). See the log file for details: {}",
        "Приложение выбирается списком рядом с кнопкой «Запустить» на главном экране. Здесь — порты и параметры этих режимов.": "Choose an app from the list next to the Start button on the main screen. Configure ports and options here.",
        "Запуск Imagine Pony, ожидание сервера...": "Starting Imagine Pony, waiting for the server...",
        "Не удалось запустить Imagine Pony: {}": "Failed to start Imagine Pony: {}",
        "Imagine Pony не поднялся за {} секунд.": "Imagine Pony did not come up within {} seconds.",
        "Запуск Imagine Pony, ожидание сервера... ({}с)": "Starting Imagine Pony, waiting for the server... ({}s)",
        (
            "Процесс Imagine Pony неожиданно завершился (код выхода: {}). "
            "Подробности — в лог-файле: {}"
        ): "The Imagine Pony process exited unexpectedly (exit code: {}). See the log file for details: {}",
        (
            "Запускать Imagine в дев-режиме (редактирование каталога стилей)"
        ): "Launch Imagine in dev mode (edit style catalog)",
        (
            "В интерфейсе самого Imagine нет переключателя дев-режима "
            "(осознанное решение — см. его документацию): дев-режим "
            "включается только здесь, тумблером, при запуске из "
            "Studio."
        ): (
            "Imagine's own interface has no dev-mode switch (a deliberate "
            "design choice — see its documentation): dev mode is only "
            "enabled here, with this toggle, when launched from Studio."
        ),
        "Запуск Imagine, ожидание сервера...": "Starting Imagine, waiting for the server...",
        "Imagine не поднялся за {} секунд.": "Imagine did not come up within {} seconds.",
        (
            "Процесс Imagine неожиданно завершился (код выхода: {}). "
            "Подробности — в лог-файле: {}"
        ): "The Imagine process exited unexpectedly (exit code: {}). See the log file for details: {}",
        "Не удалось запустить Imagine: {}": "Failed to start Imagine: {}",
        # НОВОЕ (Remote, этап 1 дорожной карты
        # ComfyUIStudio_Remote_Roadmap.md) -- ui/settings/remote_page.py
        "Удалённый доступ": "Remote access",
        (
            "Доступ к ComfyUI Studio с телефона в той же локальной "
            "сети (Remote API, этапы 1–4 дорожной карты) — pairing, "
            "realtime-статус и «терминал» с Imagine внутри уже "
            "работают, Android-приложения пока нет (см. README)."
        ): (
            "Access ComfyUI Studio from your phone on the same local "
            "network (Remote API, roadmap stages 1-4) — pairing, "
            "realtime status, and a built-in Imagine \"terminal\" already "
            "work; there's no Android app yet (see README)."
        ),
        "Включить удалённый доступ": "Enable remote access",
        "Порт Remote:": "Remote port:",
        "Разрешить доступ по локальной сети (не только с этого ПК)":
            "Allow access from the local network (not just this PC)",
        (
            "Remote начнёт слушать все сетевые интерфейсы этого ПК, "
            "а не только localhost -- любое устройство в той же "
            "локальной сети сможет обращаться к нему (без токена "
            "устройства доступа к данным всё равно не получит, см. "
            "pairing выше). Также может понадобиться разрешить порт "
            "в брандмауэре Windows."
        ): (
            "Remote will start listening on all network interfaces of "
            "this PC, not just localhost — any device on the same local "
            "network will be able to reach it (it still won't get any "
            "data without a paired device token, see pairing above). You "
            "may also need to allow the port through Windows Firewall."
        ),
        "Адрес для телефона (в этой же сети): {}": "Address for your phone (same network): {}",
        "Остановлен.": "Stopped.",
        (
            "Запущен, порт {}. Изменения порта/сети применятся "
            "после перезапуска -- выключите и включите переключатель выше."
        ): (
            "Running, port {}. Port/network changes take effect after a "
            "restart — toggle the switch above off and back on."
        ),
        "Ошибка запуска: {}": "Failed to start: {}",
        "Подключить телефон": "Connect a phone",
        "Получить код для телефона": "Get a code for your phone",
        (
            "Код: {} (действителен до {}, осталось попыток: {}). "
            "Введите его в приложении на телефоне."
        ): (
            "Code: {} (valid until {}, attempts left: {}). Enter it in "
            "the app on your phone."
        ),
        "Не удалось получить код: {}": "Failed to get a code: {}",
        "Сопряжённые устройства": "Paired devices",
        "Создано": "Created",
        "Последний раз в сети": "Last seen",
        "Статус": "Status",
        "Отозвано": "Revoked",
        "Активно": "Active",
        "Обновить": "Refresh",
        "Отозвать выбранные": "Revoke selected",
        "Не удалось получить список устройств: {}": "Failed to get the device list: {}",
        # -- SSH-доступ вне дома (этап 3 аудита), ui/settings/remote_page.py --
        "Доступ вне дома (SSH)": "Access away from home (SSH)",
        (
            "Чтобы телефон подключался к Studio не только дома: Studio настроит "
            "на этом ПК OpenSSH-сервер с урезанной учётной записью (только "
            "проброс порта), создаст ключ и сама передаст его телефону при "
            "следующем подключении -- вводить ничего вручную не нужно. Потребуется "
            "подтверждение прав администратора (UAC). Проброс порта на роутере, "
            "если ПК не доступен по IPv6, делается отдельно (см. README)."
        ): (
            "To connect to Studio from your phone away from home: Studio sets up an "
            "OpenSSH server on this PC with a restricted account (port forwarding "
            "only), creates a key and hands it to the phone on its next connection "
            "by itself - nothing to type in manually. Administrator rights "
            "confirmation (UAC) is required. Port forwarding on the router, if the "
            "PC is not reachable over IPv6, is done separately (see the README)."
        ),
        "Порт SSH-сервера:": "SSH server port:",
        "Настроить SSH-доступ…": "Set up SSH access…",
        (
            "Идёт настройка… подтвердите запрос прав администратора и "
            "дождитесь окна PowerShell (30–60 секунд)."
        ): (
            "Setting up… confirm the administrator rights prompt and wait "
            "for the PowerShell window (30-60 seconds)."
        ),
        "Адрес SSH-сервера": "SSH server address",
        (
            "Выберите адрес этого ПК, по которому телефон будет подключаться "
            "снаружи, или введите свой (IPv6, IPv4 или доменное имя)."
        ): (
            "Choose the address of this PC the phone will connect to from "
            "outside, or enter your own (IPv6, IPv4 or a domain name)."
        ),
        (
            "Глобальных IPv6-адресов не найдено -- введите адрес вручную "
            "(например, внешний IPv4 с пробросом порта на роутере)."
        ): (
            "No global IPv6 addresses found -- enter an address manually "
            "(for example, an external IPv4 with a port forwarded on the router)."
        ),
        (
            "Готово. Телефон получит профиль при следующем подключении "
            "(адрес: {}, версия ключа: {})."
        ): (
            "Done. The phone will receive the profile on its next "
            "connection (address: {}, key version: {})."
        ),
        (
            "Адрес не задан: ключ создан, но телефон не получит профиль, "
            "пока вы не повторите настройку и не укажете адрес."
        ): (
            "No address set: the key was created, but the phone will not "
            "receive the profile until you repeat the setup and specify an address."
        ),
        "Предупреждения:": "Warnings:",
        "Ошибка настройки SSH: {}": "SSH setup failed: {}",
        # -- Генератор промптов (Imagine + llama.cpp), см. ui/settings/prompt_generator_page.py --
        "Должен вмещать текст запроса, изображение и ответ (до 8192 токенов). Чем больше, тем больше видеопамяти занимает KV-кэш — а нехватка VRAM заставляет llama-server оставить часть слоёв на CPU, и генерация замедляется. 0 — взять значение из самой модели.": (
            "Must fit the request text, the image and the answer (up to 8192 tokens). The larger it is, the more VRAM the KV cache takes — and a shortage of VRAM makes llama-server keep some layers on the CPU, which slows generation down. 0 — use the value from the model itself."
        ),
        "Выгружать модели ComfyUI перед запуском:": "Unload ComfyUI models before starting:",
        "Автоматически (если не хватает VRAM)": "Automatically (if VRAM is short)",
        "Всегда": "Always",
        "Никогда": "Never",
        "Видеопамять, занятая ComfyUI, заставляет llama-server оставить часть слоёв модели на CPU — и генерация становится в разы медленнее. «Автоматически» выгружает модели ComfyUI, только если по оценке свободной видеопамяти не хватает (нужен драйвер NVIDIA); следующая генерация картинки загрузит их заново.": (
            "VRAM occupied by ComfyUI makes llama-server keep some of the model's layers on the CPU — and generation becomes several times slower. “Automatically” unloads the ComfyUI models only if, by estimate, there isn't enough free VRAM (needs the NVIDIA driver); the next image generation will load them again."
        ),
        "Макс. сторона изображения (px):": "Max image side (px):",
        "Прикреплённая картинка уменьшается до этого размера перед отправкой: чем меньше, тем меньше токенов зрения и тем быстрее обработка запроса.": (
            "An attached picture is downscaled to this size before sending: the smaller it is, the fewer vision tokens and the faster the request is processed."
        ),
        "promptgen.log — ход каждой генерации с таймингами, снимками видеопамяти и предупреждениями; в папке llama-server — полный вывод llama-server каждого запуска.": (
            "promptgen.log — the course of every generation with timings, VRAM snapshots and warnings; the llama-server folder holds the full llama-server output of every launch."
        ),
        "Кнопка генератора в Imagine запускает локальную модель GGUF через llama.cpp, отправляет ей ваш текст (и изображение, если указан mmproj), вставляет ответ в поле промпта и сразу выключает модель. Изменения применяются без перезапуска Imagine.": (
            "The generator button in Imagine runs a local GGUF model through llama.cpp, sends it your text (and an image, if mmproj is set), puts the answer into the prompt field and immediately shuts the model down. Changes apply without restarting Imagine."
        ),
        "Модель и llama.cpp": "Model and llama.cpp",
        "Папка llama.cpp:": "llama.cpp folder:",
        "Файл модели (GGUF):": "Model file (GGUF):",
        "Файл mmproj (необязательно):": "mmproj file (optional):",
        "Нужен только для работы с изображениями: в окне генератора в Imagine появится кнопка «Прикрепить изображение».": (
            "Only needed for image input: the generator window in Imagine will get an “Attach an image” button."
        ),
        "Текст перед запросом": "Text before the request",
        "Этот текст добавляется перед тем, что вы напишете в окне генератора (это не системный промпт — всё уходит одним сообщением). Метка {input} задаёт место, куда подставится ваш текст; если метки нет, текст дописывается в конец.": (
            "This text is added before whatever you type in the generator window (it is not a system prompt — everything is sent as a single message). The {input} marker sets where your text is inserted; without it, your text is appended at the end."
        ),
        "Сбросить на значение по умолчанию": "Reset to default",
        "Размер контекста (токенов):": "Context size (tokens):",
        "из модели": "from model",
        "Слои на GPU (-ngl):": "GPU layers (-ngl):",
        "авто": "auto",
        "Пусто — llama-server сам подберёт под доступную видеопамять. Можно указать число слоёв, all или auto.": (
            "Empty — llama-server picks a value to fit the available VRAM. You can enter a number of layers, all or auto."
        ),
        "Доп. папка с DLL:": "Extra DLL folder:",
        "Добавляется в PATH процесса llama-server. Для llama-server из LM Studio папка backends\\vendor\\… с CUDA-библиотеками находится автоматически; сюда нужно писать, только если автопоиск не сработал.": (
            "Added to the PATH of the llama-server process. For LM Studio's llama-server, the backends\\vendor\\… folder with the CUDA libraries is found automatically; only fill this in if auto-detection didn't work."
        ),
        "Доп. аргументы llama-server:": "Extra llama-server arguments:",
        "Добавляются в командную строку как есть — например, --reasoning off, чтобы отключить «рассуждения» у thinking-моделей.": (
            "Appended to the command line as is — for example, --reasoning off to disable “thinking” in reasoning models."
        ),
        "Укажите папку llama.cpp и файл модели — пока они не заданы, кнопка генератора в Imagine скрыта.": (
            "Set the llama.cpp folder and the model file — until they are set, the generator button in Imagine stays hidden."
        ),
        "✔ Всё найдено — генератор готов к работе.": "✔ Everything found — the generator is ready.",
        "Папки DLL, добавляемые в PATH при запуске: {}": "DLL folders added to PATH at launch: {}",
        "Выберите папку с llama-server.exe": "Select the folder with llama-server.exe",
        "Выберите файл модели GGUF": "Select the GGUF model file",
        "Выберите файл mmproj": "Select the mmproj file",
        "Выберите папку с DLL": "Select the DLL folder",
        "Модели GGUF (*.gguf);;Все файлы (*)": "GGUF models (*.gguf);;All files (*)",
        "Генератор промптов": "Prompt generator",
        "Не указана папка llama.cpp (Настройки Studio → Генератор промптов).": (
            "llama.cpp folder is not set (Studio settings → Prompt generator)."
        ),
        "Папка llama.cpp не найдена: {}": "llama.cpp folder not found: {}",
        "В папке llama.cpp нет llama-server.exe: {}": "There is no llama-server.exe in the llama.cpp folder: {}",
        "Не указан файл модели GGUF (Настройки Studio → Генератор промптов).": (
            "GGUF model file is not set (Studio settings → Prompt generator)."
        ),
        "Файл модели не найден: {}": "Model file not found: {}",
        "Файл mmproj не найден: {}": "mmproj file not found: {}",
        "Дополнительная папка с DLL не найдена: {}": "Extra DLL folder not found: {}",
        # -- История промптов, см. ui/settings/prompt_history_page.py --
        'Сохранять историю запросов (вкладка «История промптов»)': 'Save request history ("Prompt history" tab)',
        'Каждый запрос — полный текст, ответ модели, токены и время — записывается в локальную базу SQLite. Если отключить, новые запросы сохраняться не будут; уже записанные останутся.': 'Every request — full text, model output, tokens and time — is written to a local SQLite database. If turned off, new requests are not saved; existing ones stay.',
        'История промптов': 'Prompt history',
        'Все запросы, отправленные Генератору промптов из Imagine: полный текст запроса, ответ модели, токены и время. Щёлкните по заголовку столбца, чтобы отсортировать; в поиске можно указать несколько слов — найдутся записи, где есть все.': 'All requests sent to the Prompt generator from Imagine: full request text, model output, tokens and time. Click a column header to sort; you can enter several search words — records containing all of them are found.',
        'Поиск по запросу, ответу, имени изображения…': 'Search request, output, image name…',
        'Копировать вкладку': 'Copy tab',
        'Очистить всё…': 'Clear all…',
        'Сводка': 'Summary',
        'Полный запрос': 'Full request',
        'Ответ': 'Output',
        'Дата и время': 'Date and time',
        'Запрос': 'Request',
        'Изображение': 'Image',
        'Токены': 'Tokens',
        'Время, с': 'Time, s',
        'Ток/с': 'Tok/s',
        'Не удалось прочитать историю: {}': 'Could not read the history: {}',
        'да': 'yes',
        'да (имя неизвестно)': 'yes (name unknown)',
        'нет': 'no',
        'всего (запрос + ответ)': 'total (request + output)',
        'Ошибка': 'Error',
        'Стр. {} из {} · записей: {}': 'Page {} of {} · records: {}',
        'Найдено': 'Found',
        'Всего': 'Total',
        '{}: {} · токенов всего: {}': '{}: {} · total tokens: {}',
        ' · среднее время: {:.1f} с': ' · average time: {:.1f} s',
        ' · средняя скорость: {:.1f} ток/с': ' · average speed: {:.1f} tok/s',
        'Ошибка:': 'Error:',
        'Сырой ответ модели (с рассуждениями)': 'Raw model output (with reasoning)',
        'Начало': 'Started',
        'Конец': 'Finished',
        'запрос': 'request',
        'ответ': 'output',
        'всего': 'total',
        'точно, от llama-server': 'exact, from llama-server',
        'по данным llama-server': 'from llama-server timings',
        'приблизительно: число принятых частей ответа': 'approximate: number of received output chunks',
        '⚠ Ответ обрезан лимитом max_tokens': '⚠ Output was cut off by the max_tokens limit',
        'Хронология (секунды от начала задачи):': 'Timeline (seconds since the job started):',
        'старт задачи': 'job started',
        'модель загружена': 'model loaded',
        'загрузка': 'loading',
        'первый токен': 'first token',
        'обработка запроса': 'request processing',
        'ответ получен': 'output received',
        'генерация': 'generation',
        'конец задачи': 'job finished',
        'Скорость генерации': 'Generation speed',
        'ток/с': 'tok/s',
        'Модель': 'Model',
        'Контекст': 'Context',
        'Удаление записей': 'Delete records',
        'Удалить выбранные записи из истории: {}?': 'Delete the selected records from the history: {}?',
        'Очистка истории': 'Clear history',
        'Удалить ВСЮ историю запросов? Это нельзя отменить.': 'Delete the ENTIRE request history? This cannot be undone.',
        'Хранилище': 'Storage',
        'История IEditor': 'IEditor history',
        'Исходники IEditor': 'IEditor sources',
        'Результаты IEditor': 'IEditor results',
        'Кэш миниатюр PromptVault': 'PromptVault thumbnail cache',
        'Используется активным заданием или черновиком': 'Used by an active job or draft',
        'Используется несколькими записями': 'Used by multiple records',
        'Файл вне истории IEditor': 'File outside the IEditor history',
        'Хранилище недоступно': 'Storage unavailable',
        'Запись не найдена': 'Record not found',
        'Файл изменился после проверки': 'File changed after inspection',
        'Проверка хранилища…': 'Checking storage…',
        'Операции с хранилищем': 'Storage operations',
        'Некоторые операции не завершены.': 'Some operations could not be completed.',
        'Удалено': 'Deleted',
        'Завершено': 'Finished',
        'В работе': 'Active',
        'Часть данных хранилища недоступна.': 'Some storage data is unavailable.',
        'Показано {visible} из {total}. Уточните поиск.': 'Showing {visible} of {total}. Refine the search.',
        'Удалить запись': 'Remove record',
        'Очистить кэш миниатюр': 'Clear thumbnail cache',
        'Переместить файлы в корзину': 'Move files to the Recycle Bin',
        'Не удалось открыть папку': 'Could not open the folder',
        'Папка результатов ComfyUI': 'ComfyUI output folder',
        'Выбрано элементов: {count}': '{count} items selected',
        'Поиск по записям и файлам': 'Search records and files',
        'Запись или файл': 'Record or file',
        'Объём': 'Size',
        'Открыть папку': 'Open folder',
        'Папка результатов…': 'Output folder…',
        'Восстановить запись': 'Restore record',
        'Повторить незавершённые': 'Retry unfinished operations',
        # Ultimate RVC (этап RVC-1)
        "Запуск Ultimate RVC, ожидание сервера...": "Starting Ultimate RVC, waiting for the server...",
        "Запуск Ultimate RVC, ожидание сервера... ({}с)": "Starting Ultimate RVC, waiting for the server... ({}s)",
        "Процесс Ultimate RVC неожиданно завершился (код выхода: {}). Вывод процесса — в файле: {}": "The Ultimate RVC process exited unexpectedly (exit code: {}). Process output is in the file: {}",
        "Ultimate RVC неожиданно завершился (код выхода: {}). Вывод процесса — в файле: {}": "Ultimate RVC exited unexpectedly (exit code: {}). Process output is in the file: {}",
        "Ultimate RVC не поднялся за {} секунд. Вывод процесса — в файле: {}": "Ultimate RVC did not come up within {} seconds. Process output is in the file: {}",
        "Порт {} уже назначен для {}. Выберите другой порт Ultimate RVC.": "Port {} is already assigned to {}. Choose another Ultimate RVC port.",
        "Не удалось запустить Ultimate RVC: {}": "Failed to start Ultimate RVC: {}",
        "Ultimate RVC работает на порту {}": "Ultimate RVC is running on port {}",
        "Ultimate RVC запускается как отдельная программа из своей папки (со своим окружением Python) и открывается во встроенном браузере Studio. От ComfyUI он не зависит.": "Ultimate RVC runs as a separate program from its own folder (with its own Python environment) and opens in the Studio built-in browser. It does not depend on ComfyUI.",
        "Папка Ultimate RVC:": "Ultimate RVC folder:",
        "Папка Ultimate RVC": "Ultimate RVC folder",
        "Установка найдена.": "Installation found.",
        "Этот порт уже назначен для {} — выберите другой.": "This port is already assigned to {} — choose another.",
        "Доп. аргументы urvc-web:": "Extra urvc-web arguments:",
        "Необязательно. Передаются urvc-web как есть (пути с пробелами — в кавычках). Порт задаётся полем выше; если укажете свой флаг порта здесь, он будет иметь приоритет.": "Optional. Passed to urvc-web as is (quote paths with spaces). The port is set by the field above; if you specify your own port flag here, it takes priority.",
        "Запускать Ultimate RVC вместе со Studio": "Start Ultimate RVC together with Studio",
        "Управление": "Controls",
        "Открыть": "Open",
        "Ultimate RVC не запущен.": "Ultimate RVC is not running.",
        "Не найдена папка src\\ultimate_rvc — это не похоже на Ultimate RVC": "Folder src\\ultimate_rvc not found — this does not look like Ultimate RVC",
        "Не найден urvc-web в виртуальном окружении (uv\\.venv\\Scripts). Установите Ultimate RVC (urvc.ps1 install)": "urvc-web not found in the virtual environment (uv\\.venv\\Scripts). Install Ultimate RVC (urvc.ps1 install)",
        "Вернуться к настройкам, не останавливая Ultimate RVC": "Back to settings without stopping Ultimate RVC",
        "Остановить процесс Ultimate RVC": "Stop the Ultimate RVC process",
        "Сохранить файл": "Save file",
        "Повторить загрузку": "Reload page",
        "Не удалось загрузить интерфейс LM Studio. Повторите загрузку страницы.": "Could not load the LM Studio interface. Reload the page.",
        "Ultimate RVC (оригинал)": "Ultimate RVC (original)",
        "{} запущен на порту {}": "{} is running on port {}",
        "Ultimate RVC уже запущен в другом режиме. Остановите его (кнопка «Остановить» выше) и запустите заново.": "Ultimate RVC is already running in another mode. Stop it (the “Stop” button above) and start again.",
        "Не найден python в виртуальном окружении (uv\\.venv\\Scripts). Установите Ultimate RVC (urvc.ps1 install)": "Python not found in the virtual environment (uv\\.venv\\Scripts). Install Ultimate RVC (urvc.ps1 install)",
        "Что запускать — ComfyUI, Imagine, Imagine Pony или Ultimate RVC — выбирается списком рядом с кнопкой «Запустить» на главном экране. Здесь — порты и параметры этих режимов.": "What to launch — ComfyUI, Imagine, Imagine Pony or Ultimate RVC — is chosen from the list next to the “Start” button on the main screen. Ports and options for these modes are set here.",
        "Запускать и останавливать Ultimate RVC нужно на главном экране: выберите «Ultimate RVC» в списке рядом с кнопкой «Запустить».": "Start and stop Ultimate RVC from the main screen: choose “Ultimate RVC” in the list next to the “Start” button.",
    }
}


class LocalizationManager(DictLocalizationManager):
    """Менеджер языка лаунчера: держит язык в синхроне с остальными
    приложениями комплекта (shared_language.py), аналогично ThemeManager
    для тем (themes/theme_manager.py). Вся логика — в i18n_base.py; здесь
    только настройки лаунчера и его словарь ru -> en."""

    # Прежние значения — менять нельзя, иначе выбранный язык потеряется.
    settings_org = "ComfyUILauncher"
    settings_app = "ComfyUILauncher"
    languages = AVAILABLE_LANGUAGES
    default_language = DEFAULT_LANGUAGE
    translations = TRANSLATIONS
