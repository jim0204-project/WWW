# WWW: When, Where, Who (時地人)

[繁體中文](README.md) | English

![Introduction to WWW: turn your home PC into a photo NAS. Free, no cloud storage to buy. Photos by date, on a map and by person, daily backup to a folder you choose, duplicate finder and one-click renaming](docs/intro.en.png)

A photo and video manager that runs on your own Windows PC. It sorts everything by **date taken**, groups people with **face recognition**, and shows on a **map** where each photo was taken. Use it in a browser on your computer or phone. When you are away from home, Tailscale connects you to your PC.

All analysis happens on your computer. Your photos are not uploaded anywhere.

## What’s new

<!-- changes -->
**1.17.1**

- Search box stays at the top on phones
- Progress is now a thin line at the top

**1.17.0**

- Search the text inside pictures
- Search what photos show, like “dog”
- Copy the text found in a picture

**1.16.0**

- Use it in English or Traditional Chinese
- The installer speaks English too
- Place names in English
- Release notes and this image stay up to date
<!-- /changes -->

## Download and install

### [⬇ Download the installer (時地人安裝檔.exe)](https://github.com/jim0204-project/WWW/raw/main/%E6%99%82%E5%9C%B0%E4%BA%BA%E5%AE%89%E8%A3%9D%E6%AA%94.exe)

You need Windows 10 or 11 (64-bit), an internet connection and about 1.5 GB of space.

1. **Run the file.** It is not digitally signed, so your browser or Windows may warn you. In the browser choose “Keep”. If Windows shows a blue window, choose “More info” → “Run anyway”. The installer follows your Windows language; the link at the bottom left switches between English and Chinese.
2. **Location and port.** The installer gets the latest version from this repository. Keep the defaults if you are not sure.
3. **Required programs.** It checks for Python, the Visual C++ Runtime and FFmpeg. Tick “Install” for anything missing, or download it yourself.
4. **Models and data.** Each item can be downloaded for you, picked from a file you already have, or skipped.

   | Item | Used for | Size | Source |
   | --- | --- | --- | --- |
   | YuNet | Finding faces | 0.2 MB | OpenCV Zoo |
   | ArcFace (buffalo_l) | Recognizing the same person (non-commercial use only) | 275 MB | InsightFace |
   | CLIP ViT-B/16 | Sorting photos by type, searching by content | 391 MB | OpenAI, ONNX version by Xenova |
   | cities1000 and others | Offline place names | 13 MB | GeoNames |

5. **Viewing from your phone.** If you want this, the installer helps you set up Tailscale.
6. Open WWW, go to Settings and choose your photo folder. Sorting starts right away.

**Updating:** run the installer again. An old copy works too, because it always gets the latest version. Your index, names and settings are kept.

## Language

Settings → Language switches between English and Traditional Chinese. Each device remembers its own choice, and a new device follows its browser language. Changing it on the computer itself also changes the tray menu.

## Use it like an app on your phone

1. Install Tailscale on the phone and sign in with the same account as on the PC.
2. Right-click the tray icon, choose “Connect your phone (QR code)” and scan the code.
3. iPhone: Safari → Share → “Add to Home Screen”. Android: Chrome → “⋮” → “Install app” or “Add to Home screen”.

The PC has to be on while you view photos from your phone.

## Features

- **When:** photos in order of date taken. The date comes from the photo’s EXIF data, then the video’s own data, then the file name, then the modified time. “On this day” shows the same day in past years.
- **Where:** a world map. Move or zoom it to list what was taken there. Place names work offline. Names for a new country are downloaded from GeoNames; only the country code is sent, never your photo locations.
- **Who:** faces are found and grouped for you. Name one face and WWW finds the rest. Confirm or correct a few and it learns from your answers.
- **Search:** type words or numbers that appear in a picture (an account number, an amount or a name on a transfer screenshot), or something the photo shows (“dog”, “white car”, “birthday cake”), in English or Chinese. Text is read with the recognition built into Windows and content is matched with CLIP, all on your PC. The text is not included in database backups.
- **Types:** screenshots, receipts, documents, food, pets, scenery and more, recognized on your PC.
- **Organize folder:** moves files into year / month folders and names them by date taken, such as `2026_10_12_14_30.jpg`. You see a preview first and can undo it afterwards.
- **Duplicates and large files:** finds photos and videos stored more than once, look-alikes, and the files that take up the most space. Deleted files go to the Windows Recycle Bin.
- **Scheduled backup:** copies your photo folder as it is to another folder every day at the time you set. New, changed, moved and deleted files are all followed. Deleted files go to the Recycle Bin, and unusually large changes wait for your OK.
- **Fix dates:** works out the real date of pictures saved from chat apps or the web, from iCloud data, file numbers and neighboring photos. Original files are not changed.
- **Several users:** everyone has their own photo folder, timeline, map and people. This is for convenience, not protection: anyone who can open the page can switch users.
- **Database backup:** saves names, date fixes, types and settings to a folder you choose, daily or weekly. Photos are not part of this backup.

## Remote access

WWW only listens on `127.0.0.1:8088` and is not open to the internet. When “View from your phone anywhere” is on, it runs `tailscale serve`, so only devices in your own Tailscale network can connect over HTTPS. Turn the switch off to stop it.

## Move to another computer

1. Old computer: Settings → Database backup → choose a folder, such as a USB stick, and press “Back up now”.
2. New computer: install with the installer above.
3. New computer: Settings → Database backup → choose that folder → “Restore”, then choose where your photos are.

## Run from source

```powershell
py -3.10 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe tools\setup_assets.py
.venv\Scripts\python.exe tools\configure.py --port 8088 --remote 0
.venv\Scripts\pythonw.exe app.pyw --open
```

Your photo index, faces, names and settings are stored in `data\` and never leave your computer.

## License

The code in this project is released under the [MIT License](LICENSE). Models and data are downloaded separately and keep their own terms:

- Face recognition model ArcFace `w600k_r50` (InsightFace buffalo_l): **non-commercial use only**. Face detection model YuNet (OpenCV Zoo): MIT.
- Types and search model CLIP ViT-B/16 (OpenAI): MIT, ONNX files from Hugging Face `Xenova/clip-vit-base-patch16`.
- The Chinese-English word list `assets/models/zh_en.npz` is derived from [CC-CEDICT](https://cc-cedict.org) and is licensed under CC BY-SA 4.0, not MIT.
- Map tiles © OpenStreetMap contributors, loaded from OpenStreetMap while you view the map. The map component is Leaflet (BSD 2-Clause).
- Place names © GeoNames (CC BY 4.0). Chinese conversion uses OpenCC dictionaries.
