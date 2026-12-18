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

Активация окружения необязательна. При запуске `main.py` из IDE приложение автоматически использует проектное окружение `.venv`, если оно создано. Если зависимости установлены не полностью, повторите команду установки из `requirements.txt` и проверьте окружение.

```powershell
& .\.venv\Scripts\python.exe -m pip check
```

## Сетевой анализ на Windows

Для извлечения изображений из сохранённых PCAP и PCAPNG нужен **TShark**, компонент Wireshark. Для одиночного и пакетного анализа изображений TShark не требуется.

1. Скачайте **Windows x64 Installer**. [Официальная страница загрузки Wireshark](https://www.wireshark.org/download.html)
2. В установщике на странице **Choose Components** отметьте **TShark** и оставьте стандартный каталог установки. Для анализа сохранённых дампов Npcap можно пропустить. Установите Npcap, если планируете самостоятельно записывать трафик в Wireshark. [Руководство по установке Wireshark](https://www.wireshark.org/docs/wsug_html_chunked/ChBuildInstallWinInstall.html)
3. Проверьте установку в PowerShell. Команда должна вывести версию TShark. [Справка TShark](https://www.wireshark.org/docs/man-pages/tshark.html)

   ```powershell
   $tshark = Join-Path $env:ProgramFiles 'Wireshark\tshark.exe'
   & $tshark -v
   ```

   Если Wireshark установлен в другом месте, добавьте папку с `tshark.exe` в `PATH`, откройте новый PowerShell и проверьте `tshark -v`.

4. Запустите StegoGuard-Next. В разделе **Сетевой трафик** нажмите **Выбрать дамп**, откройте `.pcap` или `.pcapng` и нажмите **Извлечь изображения**. Приложение извлекает PNG и JPEG из поддерживаемых незашифрованных HTTP-ответов. Для проверки нажмите **Анализ всех** или выделите строки и выберите **Анализ выбранных**.
