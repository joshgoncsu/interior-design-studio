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
- No planhaus code has been adapted into this repo yet. Any file that adapts planhaus code will keep its license header, and the full license text will be added to this file in the same change.
