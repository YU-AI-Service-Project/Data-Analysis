# 충전기 상태 수집기

한국환경공단 「전기자동차 충전소 정보」 Open API로 대구 지역 충전기 상태를 5분마다 수집해 SQLite에 쌓는다.
AI 학습용 데이터(`ev_data_MMDD.zip`)가 여기서 나온다.

- Python 3.9 이상, 외부 라이브러리 없음
- 운영: 맥미니(M2)에서 2026.11.11 22시부터 24시간 수집 중

## 수집 방식
| 주기 | API | 하는 일 | 하루 호출 |
| --- | --- | --- | --- |
| 5분마다 | `getChargerStatus` (period=10) | 최근 10분 동안 갱신된 충전기 수집. 구간을 겹쳐서 한 번 실패해도 다음 수집이 메운다 | 288회 |
| 1시간마다 (매시 7분) | `getChargerInfo` (3페이지) | 대구 전체 충전기 기본 정보 + 상태를 다시 받아 누락 보정 | 72회 |

- 하루 약 360회로 개발계정 한도(API별 1,000회) 안에서 운영된다.
- 공공 API는 상태가 그대로여도 갱신 신호를 보내는 경우가 많다. 그래서 **직전 상태와 비교해 `stat`이 실제로 바뀐 경우만** `status_event`에 기록한다.
- 원본 응답은 `data/raw/날짜/`에 gzip으로 보관한다. 처리 방식이 바뀌어도 다시 적재할 수 있다.
- 수집 시각은 한국 시간으로 기록한다.

## 설치 (macOS 기준)
```bash
mkdir -p ~/ev_collector
cp collector.py cron.txt export.sh .env.example ~/ev_collector/   # 이 collector 폴더에서 실행
cd ~/ev_collector
cp .env.example .env              # .env 를 열어 인증키를 채운다
python3 collector.py info         # 처음 한 번: 전체 충전기 기준 상태 확보
python3 collector.py status       # 상태 수집이 되는지 확인
crontab cron.txt                  # 자동 실행 등록 (crontab -l 로 확인)
```
- 폴더는 홈 바로 아래에 둔다. 문서·데스크탑·다운로드 폴더 안에 두면 macOS 보안 때문에 cron이 막힌다.
- 시스템 설정 → 에너지에서 "자동으로 잠자기 방지"와 "정전 후 자동으로 시동"을 켠다.

## 저장 구조 (`data/ev.sqlite`)
| 테이블 | 내용 |
| --- | --- |
| `charger` | 충전기 기본 정보 (이름, 주소, 위경도, 타입, 출력, 운영기관, `first_seen`/`last_seen`) |
| `charger_current` | 충전기별 가장 최근 상태 |
| `status_event` | `stat`이 실제로 바뀐 기록. `prev_stat → stat`, `statUpdDt`(API 상태 변경 시각), `collected_at`(수집 시각), `source`(`status`/`info`) |
| `collect_log` | 호출마다 성공·실패, 받은 건수, 변경 건수 |

- 충전소 ID(`statId`) + 충전기 ID(`chgerId`)로 연결한다.
- `prev_stat`이 비어 있는 행은 처음 수집할 때 기록된 출발 상태다.

### 상태 코드
| 코드 | 의미 |
| --- | --- |
| 1 | 통신이상 |
| 2 | 충전대기 (사용 가능) |
| 3 | 충전중 |
| 4 | 운영중지 |
| 5 | 점검중 |
| 9 | 상태미확인 |

## 확인과 공유
```bash
tail -5 cron.log                                   # 최근 수집 결과
grep -c "status ok" cron.log; grep -c "실패" cron.log
./export.sh                                        # CSV 3개 → ev_data_MMDD.zip
```

## 수집 결과 메모
- 대구 등록 충전기 25,547대 (급속 50kW 이상 1,736대 / 완속 23,819대)
- 11/11 22:05 ~ 11/19 19:30: 5분 수집 2,256회 성공, 실패 21회 (약 99%)
- 하루 충전 시작·종료 약 2만 7천 회. 5분 수집이 변화의 약 98%를 잡고 나머지는 1시간 보정이 메운다
- 통신이상(1)·미확인(9)이 잠깐 떴다 돌아오는 경우가 하루 약 2천 회 있다. 학습할 때 판정 불가 구간으로 다룬다
- API의 상태 갱신 시각(`statUpdDt`)은 충전기마다 몇 분~며칠까지 제각각이다. "정보 확인 필요" 판단은 우리 수집 시각을 기준으로 한다
