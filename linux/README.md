# Advanced Comics Converter 2.5.0 — Linux

[Repository GitHub / GitHub repository](https://github.com/fconidi/Advanced-Comics-Converter)

## Versione italiana

ACC converte archivi CBZ e CBR in PDF con ordine naturale delle pagine, qualità
originale, anteprima dello stato per fumetto e verifica dell'output. La versione
2.3.0 migliora il motore importato da ACC-Windows 2.2.1 e la GUI nativa GTK.
Gli archivi originali non vengono rinominati, riparati o modificati dal nuovo motore.

Nuovo in 2.4.0: opzione «Includi sottocartelle» (attiva di default; da terminale
`--no-recursive`) per aggiungere una cartella con o senza le sue sottocartelle.

In 2.3.0: log protetti, annullamento dopo EOF, limiti del supervisore,
preferenze persistenti, filtri e durata.

### Installazione e avvio

```bash
sudo apt install ./advanced-comics-converter_2.5.0_all.deb
advanced-comics-converter --gui
```

APT installa i moduli Python richiesti. GTK 3/PyGObject e un decoder RAR sono
raccomandati; per i CBR RAR reali serve `unrar`, `7z`/`7zz`, `unar` o `bsdtar`.
La nuova conversione non richiede ImageMagick, PDFtk o GNU Parallel.
Requisiti: Python >=3.11, img2pdf >=0.6, pikepdf >=9, Pillow >=10, rarfile >=4.2.
La distribuzione deve offrire queste versioni.

Dal checkout, dopo aver installato le dipendenze:

```bash
bash advanced-comics-converter/usr/bin/advanced-comics-converter --gui
```

Senza argomenti si apre la GUI. `--directory` o percorsi senza `--gui` selezionano
la CLI. `--gui` può ricevere file e cartelle iniziali; l'integrazione desktop
supporta anche l'apertura dei fumetti con ACC.

### Uso della finestra

1. Aggiungi o trascina file CBZ/CBR e cartelle; con «Includi sottocartelle» attiva (predefinito) le cartelle sono cercate
   ricorsivamente; disattivandola si aggiungono solo i fumetti direttamente nella cartella scelta.
2. Scegli i processi (0 = automatici, massimo 4 automatici), il timeout per fumetto
   e la destinazione. Vuota: ciascun PDF resta accanto al proprio archivio.
3. Lascia qualità JPEG a 0 per conservare la qualità originale; 1–100 ricodifica
   le pagine in JPEG e appiattisce eventuale trasparenza sul bianco.
4. Premi **Converti**. Ogni riga mostra stato, pagine e percorso; selezionala per
   leggere i dettagli. Il doppio clic apre un PDF convertito/verificato.
5. **Annulla** ferma i processi attivi e quelli ancora in attesa. **Riprova falliti**
   ripete solo errori e annullamenti. **Apri log** apre il registro persistente.

La chiusura durante una conversione annulla il lavoro e attende la pulizia.
IT/EN/ES/DE/FR sono rilevate dalle impostazioni Linux, con fallback inglese;
la lingua può essere scelta nella finestra o con `--language it`.

### Schermata / Screenshot

![Finestra principale di Advanced Comics Converter Linux 2.3.0 / ACC Linux 2.3.0 main window](docs/screenshots/main-window-2.3.0.png)

### PDF esistenti e protezione dei file

Un PDF viene saltato solo se è leggibile, completo e contiene il fingerprint dello
stesso archivio e della stessa qualità. PDF creati dalla vecchia versione, estranei,
vuoti, danneggiati o associati ad archivi cambiati richiedono **Sostituisci PDF esistenti**
(o `--force`). Nessuna sostituzione automatica di PDF non verificabili.

Il nuovo PDF viene creato in un workspace privato sul volume di destinazione,
verificato e pubblicato atomicamente. Un errore mantiene il PDF precedente.
Due archivi con la stessa destinazione vengono rifiutati prima della conversione.
Le istanze di ACC si coordinano con lock per output. Gli archivi ZIP chiamati `.cbr`
sono riconosciuti dal contenuto. I symlink e le sottocartelle collegate sono esclusi
quando si aggiungono cartelle; percorsi non sicuri, link e password negli archivi
vengono rifiutati. I limiti predefiniti sono 10 GiB estratti, 40 milioni di pixel per
immagine, 20.000 elementi per archivio e 30 minuti per fumetto.

### Terminale

```bash
advanced-comics-converter --directory ~/Fumetti --jobs 2
advanced-comics-converter --cli "Tex 001.cbz" "Zagor 002.cbr"
advanced-comics-converter --directory ~/Fumetti --output-directory ~/PDF
advanced-comics-converter --directory ~/Fumetti --force
advanced-comics-converter --directory ~/Fumetti --jpeg-quality 85
advanced-comics-converter --directory ~/Fumetti --timeout-seconds 600 --language it
advanced-comics-converter --directory ~/Fumetti --json --log-file /tmp/acc.jsonl
advanced-comics-converter --check-dependencies --require-rar
```

`--json` emette avanzamenti e un risultato finale per fumetto, con campi compatibili
con il motore Windows. I messaggi leggibili dalla CLI sono localizzati; JSON e log
mantengono codici di stato stabili. Codici di uscita: 0 successo/skip, 1 errori,
2 argomenti non validi, 130 annullamento. SIGINT/SIGTERM/SIGHUP annullano il batch.

Le preferenze sono salvate in `XDG_CONFIG_HOME` (predefinito `~/.config`).
Gli argomenti espliciti prevalgono sulle preferenze; `--no-preferences` le ignora
e `--jpeg-quality 0` ripristina la qualità originale. `--force` non viene salvato.

Log e lock: `~/.local/state/advanced-comics-converter/`, rispettando `XDG_STATE_HOME`.
Ogni batch ha un registro JSONL distinto; `--log-file` permette un percorso esplicito
in append. Errori di scrittura del log sono segnalati senza perdere i risultati.
Gli errori tecnici di librerie o decoder possono seguire la lingua del sistema.

### Compatibilità con 2.1.0

Il convertitore Bash/Zenity precedente resta disponibile:

```bash
advanced-comics-converter --legacy
advanced-comics-converter --legacy --directory ~/Fumetti --jobs 2
```

`--legacy`/`--zenity` devono essere il primo argomento. Questo flusso conserva le
precedenti opzioni, riparazioni RAR su copie private, regole di skip e log; richiede
ImageMagick (per JPEG), img2pdf CLI, PDFtk, unzip, Zenity, GNU Parallel, file e tool
Linux standard. Le dipendenze legacy sono suggerite dal pacchetto, non obbligatorie.

### Compilare il pacchetto

```bash
bash setup-deb-package.sh [nuovo-pacchetto.deb]
```

La compilazione rifiuta di sovrascrivere un pacchetto esistente: passare un nuovo percorso
per ricompilazioni. Impostare `SOURCE_DATE_EPOCH` per una data riproducibile.

## English version

New in 2.4.0: an "Include subfolders" option (on by default; `--no-recursive` in the terminal)
lets you add a folder with or without its subfolders.

ACC 2.3.0 ports the Windows Python engine and workflow to a native Linux GTK desktop.
It converts CBZ/CBR archives to verified PDFs with natural page order, source SHA-256,
atomic publication, bounded parallel workers, independent timeouts and cancellation.
Original archives remain untouched. Optional JPEG quality from Linux 2.1.0 is retained.
The [main-window screenshot](docs/screenshots/main-window-2.3.0.png) appears above.

Install the `.deb` with APT, then run `advanced-comics-converter --gui`. Required modules
are Python >=3.11, img2pdf >=0.6, pikepdf >=9, Pillow >=10 and rarfile >=4.2. GTK and
PyGObject are recommended for the desktop; a RAR decoder is needed for real RAR comics.
The new engine does not require ImageMagick, PDFtk or GNU Parallel. The distribution must
provide the declared dependency versions.

Add or drop files/folders, choose a destination or leave it empty to save beside each
comic, set processes/timeout/quality and convert. Each row shows status and page count.
Double-click successful results to open the PDF. Cancel stops active and pending jobs;
retry processes only failed/cancelled comics. Closing waits for cancellation and cleanup.
Five UI languages are detected from Linux locale settings or selected explicitly.

Existing PDFs are skipped only after their contents, page count and source/quality
fingerprint are verified. Foreign, old or invalid PDFs require explicit replacement
with the checkbox or `--force`. A failed conversion leaves the previous PDF unchanged.
Conflicting batch destinations are rejected before conversion. Archive limits, unsafe
path/link rejection and output locks protect the conversion workflow.

The terminal examples above support folders (recursive by default, `--no-recursive` for the
chosen folder only), individual comics, destination,
force, JPEG quality, timeout, language and JSON events. Logs are JSONL in the XDG state
directory, or an explicit `--log-file` in append mode. Exit codes: 0 success/skip,
1 failures, 2 invalid arguments, 130 cancellation. Library/decoder errors can retain
technical messages in the system language.

Preferences use `XDG_CONFIG_HOME` (default `~/.config`). Explicit arguments override
saved values; `--no-preferences` ignores them and `--jpeg-quality 0` restores original
quality. Replacement permission (`--force`) is never remembered.

The previous Bash/Zenity engine remains available with `--legacy` as the first argument,
using its previous dependencies and behavior. The package build (`bash setup-deb-package.sh`)
refuses to overwrite existing artifacts and supports a fixed `SOURCE_DATE_EPOCH` for reproducibility.

## License and author

GPL-3.0-or-later; see the packaged `copyright` file.
Franco Conidi aka Edmond — [francoconidi.it](https://francoconidi.it),
[SysLinuxOS](https://syslinuxos.com).
