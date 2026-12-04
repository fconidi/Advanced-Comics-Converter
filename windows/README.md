# Advanced Comics Converter — ACC-Windows 2.4.0

[Italiano](#italiano) | [English](#english)

Converte fumetti CBZ e CBR in PDF con interfaccia grafica Windows o comandi PowerShell.

Novità 2.3.0: l'opzione **Includi sottocartelle** (attiva di default; `-NoRecursive` da PowerShell) permette di aggiungere una cartella con o senza le sue sottocartelle.

## Italiano

### Cartella portatile per Windows

Estrai **`ACC-Windows-2.4.0.zip`**, mantieni insieme tutti i file e fai doppio clic su **`Avvia-ACC.cmd`**. La cartella `ACC-Windows-2.4.0` contiene solo gli script necessari, `runtime` con Python e tutti i moduli incluso rarfile, `tools` con 7-Zip e le relative licenze. Non servono installazioni o pip. Questo percorso avvia `Start-ACC.ps1` direttamente, senza passare dal launcher EXE.

Il motore riconosce ZIP e RAR dal contenuto anche quando l’estensione CBZ/CBR è scambiata; l’archivio originale resta invariato.

### Eseguibile portatile per Windows

Il file **`dist/ACC-Windows-2.4.0-win64.exe`** contiene l'app, Python 3.14.8, i moduli PDF, `rarfile` e 7-Zip 26.04 per i CBR. Copia il solo `.exe` su Windows 10/11 a 64 bit e fai doppio clic come utente normale. Questa versione non richiede l'installer delle dipendenze o una connessione Internet per convertire i fumetti; usa Windows PowerShell gia presente nel sistema.

Download gratuito: [release GitHub](https://github.com/fconidi/Advanced-Comics-Converter/releases).

Il programma e nativo x64: avviatore, Python e decoder RAR sono tutti a 64 bit. All'avvio estrae i componenti in una cartella temporanea, verifica gli hash SHA-256 e apre la GUI con il PowerShell di sistema. I componenti temporanei vengono rimossi alla chiusura; PDF e log restano nelle rispettive destinazioni. Gli errori di avvio sono mostrati in una finestra e registrati in `%LOCALAPPDATA%\ACC-Windows\startup-error.log`; l'eseguibile restituisce il codice di errore del processo.

Accanto all'eseguibile si trovano il checksum `.exe.sha256` e il manifesto `.manifest.json`. Le licenze dei componenti sono incluse nel pacchetto e descritte in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

L’edizione EXE separata **`ACC-Windows-2.4.0-EXE`** contiene soltanto EXE, checksum e `LEGGIMI.txt`; il relativo ZIP è `ACC-Windows-2.4.0-EXE.zip`.

### Lingua automatica

L’app usa la lingua dell’interfaccia Windows: inglese, italiano, spagnolo, tedesco o francese. Le varianti regionali (`es-MX`, `fr-CA`, ecc.) usano la traduzione della lingua; una lingua non supportata usa l’inglese. Prima viene letto l’eventuale [override dell’utente Windows](https://learn.microsoft.com/en-us/powershell/module/international/get-winuilanguageoverride), poi la [cultura dell’interfaccia corrente](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/get-uiculture). Non serve alcuna dipendenza aggiuntiva.

Sono tradotti pulsanti, opzioni, accessibilità, avanzamento, stati e riepiloghi della GUI, CLI e messaggi dell’installer. I dettagli tecnici degli errori e i log del motore restano in inglese. Negli script si può forzare la lingua con `-Language en`, `it`, `es`, `de` o `fr`, per esempio:

```powershell
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File .\Advanced-Comics-Converter-GUI.ps1 -Language fr
```

`rarfile` è già dichiarato in `requirements.txt` e viene installato dall’installer e incluso nell’EXE. Per correggere una vecchia installazione manuale, usa lo stesso Python che avvia l’app: `python -m pip install -r .\requirements.txt`. Il controllo CBR mostra anche il comando specifico quando manca `rarfile`.

### Requisiti

Per eseguire direttamente gli script, invece della versione portatile:

- Windows 10/11 a 64 bit e Windows PowerShell 5.1 oppure PowerShell 7.
- Python 3.11 o successivo a 64 bit.
- Moduli Python elencati in `requirements.txt`: img2pdf, pikepdf, Pillow e rarfile.
- Per i CBR: 7-Zip con supporto RAR oppure unrar. Viene riconosciuto anche `UnRAR.exe` di WinRAR nelle cartelle standard.

Il nuovo motore crea il PDF direttamente: ImageMagick, Ghostscript e PDFtk non sono necessari.
Mantieni nella stessa cartella gli script `.ps1`, i due moduli `.psm1`, `comics_converter.py` e `requirements.txt`.

### Installazione

Apri PowerShell **come amministratore**, entra nella cartella dell'app ed esegui:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install-Dependencies.ps1
```

L'installer controlla prima gli strumenti presenti. Se necessario, installa Chocolatey dal bootstrap ufficiale, Python tramite il pacchetto `python314` e 7-Zip dal repository Chocolatey Community. Il pacchetto specifico mantiene le nuove installazioni sulla serie 3.14 per cui sono stati verificati i moduli binari. Installa quindi i moduli da PyPI in un ambiente dedicato: `%LOCALAPPDATA%\ACC-Windows\venv`. Controlla i codici di uscita e verifica gli strumenti dopo l'installazione; segnala anche i riavvii richiesti.

Per usare soltanto CBZ, aggiungi `-SkipRar`. Con `-NoPause` l'installer termina senza attendere INVIO.
I log dell'installazione si trovano in `%LOCALAPPDATA%\ACC-Windows\install-*.log`.

Questi controlli **non installano programmi** e non richiedono privilegi amministratore:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install-Dependencies.ps1 -CheckOnly -NoPause
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install-Dependencies.ps1 -VerifyDownloads -NoPause
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Check-Dependencies.ps1 -RequireRar -NoPause
```

`-VerifyDownloads` controlla la disponibilità HTTP delle fonti. Non esegue il bootstrap e non prova un'installazione completa.
`Check-Dependencies.ps1` verifica le dipendenze CBZ per impostazione predefinita; `-RequireRar` aggiunge quelle CBR e `-Json` produce un risultato elaborabile.

Per un'installazione manuale, installa [Python 3.14](https://www.python.org/downloads/windows/) e, per i CBR, [7-Zip](https://www.7-zip.org/download.html). Apri una nuova PowerShell nella cartella dell'app:

```powershell
py -3 -m venv "$env:LOCALAPPDATA\ACC-Windows\venv"
& "$env:LOCALAPPDATA\ACC-Windows\venv\Scripts\python.exe" -m pip install --only-binary=:all: --index-url https://pypi.org/simple/ -r .\requirements.txt
```

Il Python selezionato da `py -3` deve essere almeno 3.11. Puoi usare il percorso completo del tuo `python.exe` al suo posto. L'app riconosce l'ambiente dedicato anche senza aggiungerlo al PATH.

### Interfaccia grafica

Fai doppio clic su **`Avvia-ACC.cmd`** oppure esegui:

```powershell
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File .\Advanced-Comics-Converter-GUI.ps1
```

Per PowerShell 7 puoi usare `pwsh.exe` con gli stessi argomenti.

1. Trascina file o cartelle nell'area dedicata, oppure usa **Aggiungi file** e **Aggiungi cartella**. Con **Includi sottocartelle** attiva (predefinito) le cartelle vengono cercate ricorsivamente; disattivandola si aggiungono solo i fumetti direttamente nella cartella scelta. L'opzione vale al momento dell'aggiunta. I duplicati sono ignorati.
2. Lascia vuota la destinazione per salvare ogni PDF accanto al fumetto, oppure scegli una cartella comune.
3. Premi **Converti**. L'elenco mostra stato, pagine e percorso; la barra indica i fumetti completati e il riepilogo distingue convertiti, saltati, falliti e annullati.
4. Seleziona una riga per leggere il dettaglio, usa **Apri log**, oppure fai doppio clic su un fumetto convertito per aprire il PDF.

La finestra è ridimensionabile e rimane aperta durante e dopo il lavoro. **Annulla** interrompe il batch; **Riprova falliti** riprende soltanto file falliti o annullati. Chiudere la finestra durante il lavoro annulla i processi prima di terminarla.

**Processi = 0** sceglie automaticamente fino a quattro conversioni contemporanee, usando come riferimento l'80% dei processori logici. Puoi scegliere da 1 a 64. Il timeout predefinito è 30 minuti per fumetto.

Avvia la GUI come utente normale: il trascinamento da Esplora file può essere bloccato se l'app è eseguita come amministratore. Le scorciatoie Alt sono indicate nei pulsanti.

### Riga di comando

```powershell
# Una cartella, comprese le sottocartelle
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Advanced-Comics-Converter-Simple.ps1 -Path "C:\Fumetti" -NoPause

# Solo i fumetti direttamente nella cartella
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Advanced-Comics-Converter-Simple.ps1 -Path "C:\Fumetti" -NoRecursive -NoPause

# Un singolo fumetto, destinazione esplicita e sostituzione del PDF
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Advanced-Comics-Converter-Simple.ps1 -Path "C:\Fumetti\volume.cbz" -OutputDirectory "D:\PDF" -Force -MaxThreads 2 -NoPause
```

Senza `-Path`, la versione Simple apre un selettore di cartelle. Supporta anche `-TimeoutSeconds`, `-MaxArchiveBytes` e `-MaxImagePixels`.

| Comando | Codici di uscita |
| --- | --- |
| Simple / worker Python | `0` completato, `1` almeno un errore, `2` annullato |
| Checker / controlli installer | `0` pronto o fonti disponibili, `1` dipendenze mancanti o controllo fallito |
| Installazione | `0` completata e verificata, `1` fallita, `3` riavvio richiesto |

### Ordine, qualità e PDF esistenti

- Le pagine seguono l'ordine naturale del percorso relativo: `1, 2, 10`; i capitoli nelle sottocartelle mantengono il proprio ordine e i nomi uguali non si sovrascrivono.
- Sono accettate immagini JPG/JPEG, PNG, GIF, WebP e BMP. Per GIF animate viene usato il primo fotogramma. I JPEG compatibili vengono incorporati direttamente; gli altri formati sono incorporati senza ricompressione JPEG con perdita.
- Se un'immagine non si legge, il fumetto fallisce: non viene pubblicato un PDF con pagine mancanti. Gli altri fumetti del batch continuano.
- Il PDF viene verificato e pubblicato atomicamente dopo la conversione. Un errore o annullamento prima della pubblicazione conserva l'eventuale PDF precedente.
- **SKIP** richiede un PDF valido, immagini leggibili, numero di pagine corretto e impronta SHA-256 corrispondente all'archivio invariato. Un PDF vuoto, modificato, di un'altra origine o creato dalla versione precedente richiede **Sostituisci PDF esistenti / `-Force`**.
- Due archivi destinati allo stesso nome PDF vengono segnalati prima dell'avvio. Le istanze indipendenti usano un blocco per destinazione e cartelle temporanee distinte.

I log dei batch si trovano in `%LOCALAPPDATA%\ACC-Windows\Logs`; i temporanei della conversione sono creati sul volume di destinazione e rimossi dopo il lavoro. Per impostazione predefinita un archivio può contenere al massimo 20.000 voci, 10 GiB dichiarati non compressi e 40 milioni di pixel per immagine. Archivi cifrati, collegamenti e percorsi che escono dall'archivio sono rifiutati. Serve spazio libero per le immagini estratte e il PDF.

### Ricostruire l'eseguibile

Su Linux o Windows, con Python 3.11+, 7-Zip e Go 1.27+ disponibili:

```powershell
python build_windows.py
```

La prima compilazione scarica il Python embeddable e i componenti ufficiali 7-Zip, verifica gli SHA-256 e scarica da PyPI i wheel Windows x64. Le successive riutilizzano `.build-cache`. L'output si trova in `dist/`. Non vengono eseguiti installer o modificati i programmi di sistema.

Per creare anche la cartella pulita e il relativo ZIP: `python build_windows.py --script-share ACC-Windows-2.4.0 --share ACC-Windows-2.4.0-EXE`. La destinazione deve essere nuova. Puoi impostare `--cache`, `--wheels`, `--output` e `--go /percorso/go`; `--payload` esporta anche la cartella del programma. Questa destinazione deve essere nuova. Il launcher Go incorpora un archivio ZIP e avvia la stessa GUI PowerShell; usa solo la libreria standard e si compila per `windows/amd64`, anche da Linux. Go serve solo per la build.

## English

The portable executable **`dist/ACC-Windows-2.4.0-win64.exe`** includes Python, all PDF modules and the CBR decoder. The launcher and every native component are exclusively x64. Copy this single file to 64-bit Windows 10/11 and double-click it as a regular user. No dependency installation or Internet access is required for conversion. It uses the system Windows PowerShell, verifies extracted file hashes and removes the temporary components after the GUI exits. Startup errors are shown and logged; child exit codes are preserved. ZIP and RAR content is detected even if the CBZ/CBR extension is swapped; the original archive is unchanged.

The portable folder `ACC-Windows-2.4.0` and its ZIP include only the necessary GUI scripts, Python runtime, PDF/RAR modules, 7-Zip and licenses. Extract the entire ZIP and double-click `Avvia-ACC.cmd`. The separate EXE edition is in `ACC-Windows-2.4.0-EXE`. The portable runtime includes `rarfile`; no pip installation is needed. The UI detects the Windows display language and supports EN/IT/ES/DE/FR, falling back to English. Regional variants are supported. Scripts accept `-Language` to override detection. Technical diagnostics and engine logs remain in English.

ACC-Windows converts CBZ/CBR comics into PDFs through a resizable Windows Forms GUI or a PowerShell CLI. Requirements: 64-bit Windows 10/11, PowerShell 5.1 or 7, Python 3.11+, the modules in `requirements.txt`, and 7-Zip/unrar for CBR files. Keep all scripts, modules and the Python worker together.

Run `Install-Dependencies.ps1` from an elevated PowerShell. It installs missing tools through the official Chocolatey bootstrap and Community repository, using `python314` to keep new Python installations on the tested 3.14 series. It installs binary Python packages from PyPI into `%LOCALAPPDATA%\ACC-Windows\venv` and verifies the result. ImageMagick, Ghostscript and PDFtk are no longer required. `-SkipRar` installs only the CBZ requirements; `-CheckOnly` and `-VerifyDownloads` perform checks without installing software.

Launch `Avvia-ACC.cmd` or use the GUI command above with `-STA`. Run the GUI as a regular user to enable Explorer drag and drop. Add files/folders, choose an optional destination, and click **Converti**. The window stays open and displays per-file progress, page counts, detailed errors, cancellation, failed-file retry and log access. Double-click successful files to open their PDF.

The CLI accepts one archive or a folder with `-Path` (scanned recursively; `-NoRecursive` limits it to the comics directly inside); the GUI has an **Include subfolders** checkbox, on by default, applied when a folder is added; `-OutputDirectory`, `-MaxThreads`, `-TimeoutSeconds` and `-Force` customize the batch. `-NoPause` enables unattended use. Automatic concurrency is capped at four archives. Conversion exit codes are `0` success, `1` failure and `2` cancellation; installation can return `3` when a restart is needed.

Pages use natural ordering of their relative paths, preserving chapter folders and duplicate filenames. The worker preserves image quality and uses the first frame of animated GIFs. Unreadable images fail the entire comic instead of creating incomplete PDFs. Output is validated before atomic publication; failed replacements preserve existing PDFs. Existing files are skipped only after PDF/image validation, page count and matching source SHA-256 checks. Legacy, invalid or changed PDFs require `-Force`.

Default limits: 20,000 archive entries, 10 GiB uncompressed data, 40 million pixels per image and a 30-minute conversion timeout. Encrypted archives, links and unsafe paths are rejected. Logs are stored under `%LOCALAPPDATA%\ACC-Windows\Logs`.

Rebuild the executable with `python build_windows.py` on Linux or Windows with Python 3.11+, 7-Zip and Go 1.27+. Use `--go` if the compiler is outside PATH. Official binary downloads are hash-checked; Windows wheels are downloaded from PyPI. The launcher uses Go's standard library only and cross-compiles to `windows/amd64`. The generated executable, checksum and file manifest are placed in `dist/`; caches are stored under `.build-cache/`. Third-party notices and original licenses are included.

## Autore / Author

Franco Conidi aka Edmond — [francoconidi.it](https://francoconidi.it), [syslinuxos.com](https://syslinuxos.com).

[Video dimostrativo della versione precedente](https://www.youtube.com/watch?v=4k-5JvSYeko) · [Download](https://github.com/fconidi/Advanced-Comics-Converter/releases)
