# Third-party notices

Python and JavaScript packages are installed by `pip` and `npm`. Versions are the ones used while developing this phase.

ReplayStudio is included as an unmodified jar built from commit `a2e312635cd305d0dd57218b810c6088b59c18b0`. License: LGPL-3.0 or later (`extractor/third_party/ReplayStudio-LGPL-3.0.txt`). Source: https://github.com/ReplayMod/ReplayStudio/tree/a2e312635cd305d0dd57218b810c6088b59c18b0 . This program does not modify ReplayStudio. A modified ReplayStudio would need to be released under that license.

The extractor classpath in `extractor/dist/libs` also contains, unmodified:

| Jar | License |
| --- | --- |
| viaVersion.jar (ReplayStudio prebundled) | shipped as ReplayStudio bundles it |
| guava-17.0.jar | Apache-2.0 |
| gson-2.3.1.jar | Apache-2.0 |
| fastutil-8.3.1.jar | Apache-2.0 |
| commons-lang3-3.3.2.jar | Apache-2.0 |
| commons-collections4-4.0.jar | Apache-2.0 |
| commons-cli-1.2.jar | Apache-2.0 |
| opennbt-0a02214.jar | MIT |

`extractor/data/entities.json` and `sounds.json` are from PrismarineJS minecraft-data commit `00cce56d0312a2d2d667a1a276e0a445fadc382c` (MIT). https://github.com/PrismarineJS/minecraft-data

A Temurin 17 JDK is downloaded on first extract when Java 17+ is not already installed. It is not committed. Temurin is GPL-2.0 with the Classpath Exception. https://adoptium.net/

FFmpeg and FFprobe are separate programs. They are not linked into this app and they are not committed. If they are not already installed, the app downloads an LGPL static build from [FFmpeg-Builds](https://github.com/FFmpeg-Builds/FFmpeg-Builds) (BtbN autobuilds; no GPL-only libraries) into `tools/ffmpeg`. The rolling file is `ffmpeg-n8.1-latest-win64-lgpl-8.1.zip`. The fallback pin is the 2026-07-31 autobuild `ffmpeg-n7.1.5-12-g1fdbca85aa-win64-lgpl-7.1.zip`. FFmpeg itself is LGPL-2.1 or later for that build. This program does not modify FFmpeg.

## Python

| Package | Version | License |
| --- | --- | --- |
| fastapi | 0.165.0 | MIT |
| starlette | 1.10.0 | BSD-3-Clause |
| uvicorn | 0.55.0 | BSD-3-Clause |
| httpx | 0.29.0 | BSD-3-Clause |
| jsonschema | 4.23.0 | MIT |
| referencing | 0.37.0 | MIT |
| attrs | 26.1.0 | MIT |
| rpds-py | 2026.9.1 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| h11 | 0.16.0 | MIT |
| pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| anyio | 4.16.0 | MIT |
| idna | 3.20 | BSD-3-Clause |
| certifi | 2026.11.20 | MPL-2.0 |
| click | 8.5.1 | BSD-3-Clause |
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.5 | MIT |
| opentelemetry-api | 1.45.2 | Apache-2.0 |
| pytest (tests only) | 9.2.0 | MIT |
| pluggy | 1.7.0 | MIT |
| iniconfig | 2.3.1 | MIT |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pygments | 2.21.0 | BSD-2-Clause |

## JavaScript

| Package | Version | License |
| --- | --- | --- |
| react | 18.3.1 | MIT |
| react-dom | 18.3.1 | MIT |
| vite | 6.4.6 | MIT |
| typescript | 5.9.3 | Apache-2.0 |
| @vitejs/plugin-react | 4.7.0 | MIT |
| @types/react | 18.3.32 | MIT |
| @types/react-dom | 18.3.7 | MIT |

Other packages that `npm install` pulls in stay in `node_modules` and are not committed.
