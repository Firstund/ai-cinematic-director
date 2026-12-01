# 추출기 (개발용)

사용자는 이 폴더를 빌드하지 않습니다. `dist/`에 미리 만든 jar가 있고, Java 17 이상이 없으면 첫 추출 때 Temurin 17 JDK를 받습니다.

이 코드는 ReplayStudio를 수정하지 않습니다. ReplayStudio는 LGPL-3.0 이상이며, 커밋 `a2e312635cd305d0dd57218b810c6088b59c18b0`의 jar를 그대로 넣었습니다. 라이선스 원문은 `third_party/ReplayStudio-LGPL-3.0.txt`입니다. 소스는 https://github.com/ReplayMod/ReplayStudio/tree/a2e312635cd305d0dd57218b810c6088b59c18b0 입니다.

다시 빌드할 때만:

```bash
./extractor/build.sh
```

JDK 8은 ReplayStudio를 컴파일할 때만 필요하고, 스크립트가 받습니다. 실행은 Java 17 이상입니다.
