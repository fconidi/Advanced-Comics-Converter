# Advanced Comics Converter (ACC) — Linux (.deb) e/and Windows

**Un solo repository per Linux (pacchetto `.deb`) e Windows 10/11.**
**One repository for Linux (`.deb` package) and Windows 10/11.**

Converte fumetti **CBZ e CBR in PDF**. Gratuito e open source.
Converts **CBZ and CBR comics to PDF**. Free and open source.

[Italiano](#italiano) · [English](#english)

## Download

| Sistema / System | File ([release v2.5.0](https://github.com/fconidi/Advanced-Comics-Converter/releases/latest)) | Versione / Version |
|---|---|---|
| Linux (Debian e derivate / and derivatives) | `advanced-comics-converter_2.5.0_all.deb` | 2.5.0 |
| Windows 10/11 x64 | `ACC-Windows-2.4.0-EXE.zip` | 2.4.0 |

Checksum: `SHA256SUMS.txt`.

## Schermate / Screenshots

### Linux

![ACC su Linux / ACC on Linux](docs/images/linux-main.png)

### Windows — video (versione precedente / previous version)

[![Video ACC-Windows](https://img.youtube.com/vi/4k-5JvSYeko/hqdefault.jpg)](https://www.youtube.com/watch?v=4k-5JvSYeko)

## Italiano

### Installazione su Linux

```bash
sudo apt install ./advanced-comics-converter_2.5.0_all.deb
advanced-comics-converter --gui
```

APT installa le dipendenze Python (Python 3.11+). Per i CBR serve un decoder RAR:
`unrar`, `7z`, `unar` o `bsdtar`.

### Installazione su Windows

1. Scarica ed estrai `ACC-Windows-2.4.0-EXE.zip`.
2. Doppio clic su `ACC-Windows-2.4.0-win64.exe`, come utente normale.

Non serve installare altro: Python, moduli PDF e 7-Zip sono inclusi.

### Uso

1. Trascina file o cartelle nella finestra, oppure usa **Aggiungi file** / **Aggiungi cartella**.
   **Includi sottocartelle** è attiva per impostazione predefinita.
2. Scegli la cartella di destinazione; se vuota, ogni PDF è salvato accanto al fumetto.
3. Imposta se serve processi (0 = automatico), timeout e **Sostituisci PDF esistenti**.
   Su Linux è disponibile anche la qualità JPEG (0 = originale).
4. Premi **Converti**. Ogni riga mostra stato e pagine; doppio clic apre il PDF.
5. **Annulla** ferma il lavoro, **Riprova falliti** ripete gli errori, **Apri log** mostra i dettagli.

Gli archivi originali non vengono modificati. Un PDF è saltato solo se valido e
corrispondente all'archivio invariato.

### Terminale (Linux)

```bash
advanced-comics-converter --directory ~/Fumetti
advanced-comics-converter --directory ~/Fumetti --output-directory ~/PDF
advanced-comics-converter --cli "Tex 001.cbz" "Zagor 002.cbr"
advanced-comics-converter --directory ~/Fumetti --no-recursive --force
```

### Lingue

Italiano, inglese, spagnolo, tedesco e francese, rilevate dal sistema.

## English

### Install on Linux

```bash
sudo apt install ./advanced-comics-converter_2.5.0_all.deb
advanced-comics-converter --gui
```

APT installs the Python dependencies (Python 3.11+). CBR files need a RAR decoder:
`unrar`, `7z`, `unar` or `bsdtar`.

### Install on Windows

1. Download and extract `ACC-Windows-2.4.0-EXE.zip`.
2. Double-click `ACC-Windows-2.4.0-win64.exe` as a regular user.

Nothing else to install: Python, PDF modules and 7-Zip are included.

### Usage

1. Drop files or folders on the window, or add them with the buttons.
   **Include subfolders** is on by default.
2. Choose an output folder; leave it empty to save each PDF beside its comic.
3. Optionally set processes (0 = automatic), timeout and replacement of existing PDFs.
   Linux also offers JPEG quality (0 = original).
4. Start the conversion. Each row shows status and page count; double-click opens the PDF.
5. You can cancel, retry failed comics and open the log.

Original archives are never modified. A PDF is skipped only when it is valid and
matches the unchanged archive. The terminal commands above work on Linux.

### Languages

English, Italian, Spanish, German and French, detected from the system.

## Documentazione completa / Full documentation

- [Linux](linux/README.md): opzioni, limiti, log, compilazione / options, limits, logs, build.
- [Windows](windows/README.md): riga di comando, codici di uscita, compilazione / command line, exit codes, build.
- Changelog: [Linux](linux/CHANGELOG.md) · [Windows](windows/CHANGELOG.md)

## Licenza / License

GPL-3.0-or-later — [LICENSE](LICENSE). Franco Conidi — [francoconidi.it](https://francoconidi.it) · [syslinuxos.com](https://syslinuxos.com)
