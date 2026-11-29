# Data-Analysis

WattUp 데이터 수집·분석 저장소

| 폴더 | 내용 |
| --- | --- |
| [collector](collector/README.md) | 한국환경공단 충전소 API 상태 수집기 (5분 / 1시간 주기, SQLite) |
| [docs/data-spec.md](docs/data-spec.md) | 데이터 명세서: 필드 뜻, 상태·타입 코드, 팀 공통 판정 기준, 데이터 품질 이슈 |

- 인증키(`.env`)와 수집 데이터(`data/`, `*.zip`)는 저장소에 올리지 않는다.
- 학습·예측 모델은 [AI-Server](https://github.com/YU-AI-Service-Project/AI-Server) 저장소에 있다.
