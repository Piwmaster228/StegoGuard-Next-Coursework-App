# StegoGuard-Next

Настольное приложение для статистического стегоанализа PNG и JPEG. Поддерживает одиночную и пакетную проверку, анализ изображений из сохранённых PCAP/PCAPNG, локальную историю и экспорт отчётов.

**Автор** — Дубенец Даниил Иванович, 4 курс, группа СДП-КБ-231, специальность 6-05-0533-12 «Кибербезопасность». Гродненский государственный университет имени Янки Купалы.

## Требования

Windows x64, Git и Python **3.11.9** с Tkinter и pip. Для клонирования нужен доступ к приватному репозиторию. Модели входят в комплект и работают на CPU.

## Как запустить

Выполните в PowerShell.

```powershell
git clone https://github.com/Piwmaster228/StegoGuard-Next-Coursework-App.git
cd StegoGuard-Next-Coursework-App
py -3.11 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe main.py
```

Эти команды запускаются без активации окружения. Для анализа сохранённых сетевых дампов установите Wireshark с компонентом TShark. Для проверки изображений TShark не требуется.
