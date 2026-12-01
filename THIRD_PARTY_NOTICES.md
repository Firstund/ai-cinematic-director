# Third-party notices

Phase 1 does not copy third-party source into this repository. `pip` and `npm` install the packages below. Versions are the ones used while developing this phase.

ReplayStudio is not included. Phase 0 recorded its license as LGPL-3.0 or later. A later phase may call it as a separate program. Modifications to ReplayStudio itself would need to be released under that license.

## Python

| Package | Version | License |
| --- | --- | --- |
| fastapi | 0.165.0 | MIT |
| starlette | 1.10.0 | BSD-3-Clause |
| uvicorn | 0.55.0 | BSD-3-Clause |
| httpx | 0.29.0 | BSD-3-Clause |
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
