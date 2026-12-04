"""Verify the portable engine with real CBZ/CBR conversions, without opening the GUI."""

import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

# Python's isolated mode excludes the script directory from sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import comics_converter as converter


def run_self_test(root, rar_tool=None):
    root = Path(root)
    dependencies = converter.check_dependencies(require_rar=True)
    if not dependencies["Ready"]:
        raise RuntimeError("; ".join(dependencies["Missing"]))
    import pikepdf
    from PIL import Image
    def page_images(page):
        return (page.get_images(recursive=False) if hasattr(page, "get_images") else page.images).values()
    rar_tool = str(rar_tool or root / "tools/7z.exe")
    if not Path(rar_tool).is_file():
        raise RuntimeError("Bundled RAR decoder not found")
    with tempfile.TemporaryDirectory(prefix="acc-self-test-") as temporary:
        work = Path(temporary)
        cbz = work / "comic [1] è.cbz"
        with zipfile.ZipFile(cbz, "w") as archive:
            for name, color in (("10.png", "blue"), ("2.png", "red")):
                data = io.BytesIO()
                Image.new("RGB", (4, 4), color).save(data, format="PNG")
                archive.writestr(name, data.getvalue())
        cbr = work / "comic [2] è.cbr"
        shutil.copyfile(root / "tests/fixtures/comic.cbr", cbr)
        pages = {}
        for extension, source in (("CBZ", cbz), ("CBR", cbr)):
            result = converter.convert_comic(source, rar_tool=rar_tool, timeout_seconds=60)
            if result["Status"] != "SUCCESS" or result["Pages"] != 2:
                raise RuntimeError(f"{extension} conversion failed: {result}")
            with pikepdf.open(result["Output"]) as pdf:
                if len(pdf.pages) != 2:
                    raise RuntimeError("Wrong PDF page count")
                for page in pdf.pages:
                    for image in page_images(page):
                        pikepdf.PdfImage(image).as_pil_image().load()
                if extension == "CBZ":
                    first = next(iter(page_images(pdf.pages[0])))
                    if pikepdf.PdfImage(first).as_pil_image().convert("RGB").getpixel((0, 0)) != (255, 0, 0):
                        raise RuntimeError("Natural page order was not preserved")
            pages[extension] = 2
        skipped = converter.convert_comic(cbz, rar_tool=rar_tool)
        if skipped["Status"] != "SKIP":
            raise RuntimeError("Existing verified PDF was not skipped")
    return {"Version": converter.VERSION, "Dependencies": dependencies,
            "Conversions": pages, "NaturalOrder": True, "ExistingPDFSkipped": True,
            "RarTool": rar_tool}


if __name__ == "__main__":
    print(json.dumps(run_self_test(Path(__file__).resolve().parent), ensure_ascii=True))
