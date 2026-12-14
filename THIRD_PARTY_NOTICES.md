# Third-party notices

## three.js

- Source: https://github.com/mrdoob/three.js (r147, `three@0.147.0` on npm)
- License: MIT. Copyright © 2010-2022 three.js authors.
- Not copied into this repo. The viewer page loads `build/three.min.js` and `examples/js/controls/OrbitControls.js` from jsDelivr when its 3D tab first opens, pinned to that version with integrity hashes (`viewer/viewer.js`).

## Inter and JetBrains Mono

- Loaded by the viewer page from Google Fonts. Both are under the SIL Open Font License 1.1. Not copied into this repo.

## planhaus

- Source: https://github.com/pepuscz/planhaus
- License: MIT. Copyright (c) 2026 Josef Gattermayer.
- Used as a reference for the rules-table format, the geometry check logic and agent patterns (SPEC §8, §15).
- Adapted into this repo: the values and wording of four rules in `rules/general.yaml` (DOOR-01, WIN-01, GEOM-01, CIRC-01), from planhaus's `scripts/rules/clearances.yaml`, converted from centimetres to inches. That file carries a license header. No planhaus code is used: the checker (`scripts/check_rules.py`) is written for this repo's schema. Any other file that adapts planhaus code or data will keep its license header too.

The full license text, as the license requires:

```
MIT License

Copyright (c) 2026 Josef Gattermayer

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
