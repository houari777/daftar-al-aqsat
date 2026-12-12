# Bundled Arabic font

Noto Sans Arabic — Regular, SemiBold and Bold — copied unmodified from
the Debian `fonts-noto-core` package (upstream:
https://github.com/googlei18n/noto-fonts).

Licence: SIL Open Font License 1.1 (see `OFL.txt` in this folder).
The OFL allows bundling/embedding the font with software provided the
licence text travels with it, which the PyInstaller build does by
including this whole `assets` folder.

Used by: the Qt UI (`ui/theme.py` registers these files at startup and
puts "Noto Sans Arabic" first in the font stack) and PDF generation
(`services/pdf_text.py` prefers the bundled Regular over system fonts),
so Arabic renders identically offline on any Windows machine.
