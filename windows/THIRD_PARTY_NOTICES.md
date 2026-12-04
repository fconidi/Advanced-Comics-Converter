# Componenti inclusi nel pacchetto Windows

ACC-Windows utilizza componenti di terze parti. Le licenze originali sono conservate nel pacchetto:

- **Python**: `runtime/LICENSE.txt`. Sorgenti e distribuzioni: https://www.python.org/.
- **img2pdf, pikepdf, Pillow, rarfile, lxml e packaging**: licenze, autori e metadati nelle rispettive cartelle `runtime/Lib/site-packages/*.dist-info/`, incluse le sottocartelle `licenses` quando presenti. Distribuzioni: https://pypi.org/.
- **7-Zip**: `tools/License.txt` e `tools/readme.txt`. Sorgenti della versione utilizzata: https://github.com/ip7z/7zip/releases/tag/26.04.
- **Runtime Go del launcher x64**, nell'edizione EXE: licenza BSD in `GO-LICENSE.txt`. Sorgenti del launcher ACC in `launcher/`; sorgenti Go: https://go.dev/dl/.

Il pacchetto usa Windows PowerShell e Windows Forms forniti dal sistema operativo; non include una copia di Windows o di PowerShell.

Nell'edizione EXE, versioni e impronte SHA-256 dei file inclusi si trovano in `BUILD-MANIFEST.json` e nel file `.manifest.json` accanto all'eseguibile. La cartella portatile conserva le licenze di Python, dei moduli e di 7-Zip nei percorsi indicati sopra; non utilizza il launcher Go.
