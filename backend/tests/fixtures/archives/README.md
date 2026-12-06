# Archive fixtures

The four `safe.*` files contain only `folder/main.txt` with the five bytes `hello`. They are synthetic and contain no personal data.

Regenerate them with:

```bash
python backend/tests/fixtures/archives/generate_fixtures.py
```

ZIP, tar.gz and RAR4 are generated with Python's standard library. The RAR fixture uses an uncompressed RAR4 member and is validated with libarchive; no proprietary RAR executable is needed. The 7z fixture requires the local `7zz` command only while regenerating fixtures. Runtime and CI need only libarchive-c and libarchive.
