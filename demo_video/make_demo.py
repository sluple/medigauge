"""메디게이지 시연 영상 자동 생성 (Playwright + CDP screencast + ffmpeg).

실행:  python demo_video/make_demo.py
결과:  demo_video/medigauge_demo.mp4
앱을 로컬에서 직접 띄워 조작하며, 자막/커서/강조를 DOM 오버레이로 그린다. DB는 읽기만 한다.
"""
import base64, os, subprocess, sys, tempfile, time
from pathlib import Path
import imageio_ffmpeg
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "medigauge_demo.mp4"
PORT = 5057
URL = f"http://127.0.0.1:{PORT}"
W, H = 1920, 1080
HOSP = "순천향대학교부속 천안병원"

OVERLAY_JS = r"""
(() => {
  if (window.__ov) return;
  if (!document.body) { document.addEventListener('DOMContentLoaded', () => window.__ovInit && window.__ovInit()); }
  window.__ovInit = () => { if (window.__ov || !document.body) return; window.__ov = true;
  const css = document.createElement('style');
  css.textContent = `
  #ov-cap{position:fixed;left:50%;bottom:44px;transform:translateX(-50%);z-index:2147483000;display:flex;gap:16px;align-items:center;
    background:rgba(15,23,42,.86);color:#fff;padding:18px 32px;border-radius:16px;font:700 30px/1.4 Pretendard,'Malgun Gothic',sans-serif;
    max-width:1500px;box-shadow:0 10px 40px rgba(0,0,0,.35);transition:opacity .25s}
  #ov-cap .b{background:#facc15;color:#111;border-radius:999px;min-width:44px;height:44px;display:flex;align-items:center;justify-content:center;font-size:24px}
  #ov-cur{position:fixed;left:-50px;top:-50px;width:34px;height:34px;margin:-17px 0 0 -17px;border-radius:50%;background:rgba(250,204,21,.55);
    border:3px solid #eab308;z-index:2147483001;pointer-events:none;transition:left .6s ease,top .6s ease,transform .15s}
  #ov-cur.click{transform:scale(.6)}
  #ov-hl{position:fixed;z-index:2147482999;border:5px solid #facc15;border-radius:12px;pointer-events:none;
    box-shadow:0 0 0 9999px rgba(0,0,0,.28);transition:all .3s;display:none}
  #ov-card{position:fixed;inset:0;z-index:2147483002;background:linear-gradient(135deg,#1e3a8a,#0f172a);color:#fff;display:none;
    flex-direction:column;align-items:center;justify-content:center;gap:20px;font-family:Pretendard,'Malgun Gothic',sans-serif;text-align:center}
  #ov-card h1{font-size:96px;margin:0} #ov-card p{font-size:36px;margin:0;opacity:.85}`;
  document.head.appendChild(css);
  const mk=(id)=>{const e=document.createElement('div');e.id=id;document.body.appendChild(e);return e};
  mk('ov-cap').style.opacity=0; mk('ov-cur'); mk('ov-hl'); mk('ov-card');
  window.ovCap=(n,t)=>{const c=document.getElementById('ov-cap');
    if(!t){c.style.opacity=0;return}
    c.innerHTML=`<span>${t}</span>`;c.style.opacity=1};
  window.ovCur=(x,y)=>{const c=document.getElementById('ov-cur');c.style.left=x+'px';c.style.top=y+'px'};
  window.ovClick=()=>{const c=document.getElementById('ov-cur');c.classList.add('click');setTimeout(()=>c.classList.remove('click'),180)};
  window.ovHl=(r)=>{const h=document.getElementById('ov-hl');
    if(!r){h.style.display='none';return}
    Object.assign(h.style,{display:'block',left:r.x-8+'px',top:r.y-8+'px',width:r.width+16+'px',height:r.height+16+'px'})};
  window.ovCard=(a,b)=>{const c=document.getElementById('ov-card');
    if(!a){c.style.display='none';return}
    c.innerHTML=`<h1>${a}</h1><p>${b||''}</p>`;c.style.display='flex'};
  }; window.__ovInit();
})();
"""


class Director:
    def __init__(self, page, frames):
        self.p, self.frames, self.marks = page, frames, []

    def mark(self, name):
        self.marks.append((name, len(self.frames)))

    def wait(self, s):
        self.p.wait_for_timeout(int(s * 1000))

    def cap(self, n, text, hold=0):
        self.p.evaluate("([n,t])=>window.ovCap(n,t)", [n, text])
        self.wait(hold)

    def card(self, a, b="", hold=2.5):
        self.p.evaluate("([a,b])=>window.ovCard(a,b)", [a, b])
        self.wait(hold)
        self.p.evaluate("()=>window.ovCard(null)")

    def hl(self, loc, hold=2.0):
        loc.scroll_into_view_if_needed()
        r = loc.bounding_box()
        self.p.evaluate("r=>window.ovHl(r)", r)
        self.wait(hold)
        self.p.evaluate("()=>window.ovHl(null)")

    def move(self, loc):
        loc.scroll_into_view_if_needed()
        b = loc.bounding_box()
        x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        self.p.evaluate("([x,y])=>window.ovCur(x,y)", [x, y])
        self.p.mouse.move(x, y, steps=8)
        self.wait(0.7)

    def click(self, loc):
        self.move(loc)
        self.p.evaluate("()=>window.ovClick()")
        self.wait(0.15)
        loc.click()
        self.wait(0.6)

    def type(self, loc, text):
        self.click(loc)
        loc.fill("")
        loc.press_sequentially(text, delay=140)
        self.wait(0.8)

    def pick_hospital(self, input_id, query):
        self.type(self.p.locator(f"#{input_id}"), query)
        self.click(self.p.locator(".diag-search-item").first)


def start_server():
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    code = f"from app import app; app.run(port={PORT}, threaded=True)"
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    import urllib.request
    for _ in range(60):
        try:
            urllib.request.urlopen(URL, timeout=1)
            return proc
        except Exception:
            time.sleep(0.5)
    proc.kill()
    raise RuntimeError("서버 기동 실패")


def main():
    frames_dir = Path(tempfile.mkdtemp(prefix="mg_frames_"))
    frames = []  # (path, timestamp)
    server = start_server()
    try:
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            ctx = br.new_context(viewport={"width": W, "height": H}, device_scale_factor=1)
            page = ctx.new_page()
            page.add_init_script(OVERLAY_JS)
            cdp = ctx.new_cdp_session(page)

            def on_frame(ev):
                path = frames_dir / f"f{len(frames):06d}.jpg"
                path.write_bytes(base64.b64decode(ev["data"]))
                frames.append((path, ev["metadata"]["timestamp"]))
                cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})

            cdp.on("Page.screencastFrame", on_frame)

            page.goto(URL)
            page.evaluate(OVERLAY_JS)
            page.wait_for_timeout(1500)
            cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 90, "maxWidth": W, "maxHeight": H, "everyNthFrame": 1})
            d = Director(page, frames)
            nav = lambda name: page.locator(f".nav-item[data-panel='{name}']")

            d.mark("01_intro")
            d.card("메디게이지", "병원 재무제표 수집 · 비교 · AI 진단 서비스", 3)

            d.mark("02_collect")
            # 1. 데이터 수집
            d.cap(None, "HASPA 공시 데이터를 수집해 병원 재무제표를 한곳에 모읍니다", 3)
            d.hl(page.locator("#panel-collect .card").first, 2.5)
            d.cap(None, "병원 수·연도별 수집 현황을 한눈에 확인", 0)
            d.click(page.get_by_role("button", name="새로고침"))
            d.hl(page.locator("#stats-body"), 3)

            d.mark("03_finance")
            # 2. 재무제표 조회
            d.click(nav("finance"))
            d.cap(None, "병원을 검색해 재무상태표와 손익계산서를 조회합니다", 0)
            d.pick_hospital("finance-hosp-search", HOSP)
            d.wait(1.5)
            d.hl(page.locator("#fin-panel-bs .card").first, 3)
            d.click(page.locator(".fin-tab[data-tab='is']"))
            d.cap(None, "손익계산서: 의료수익 · 의료비용 · 당기순이익", 0)
            d.hl(page.locator("#fin-panel-is .card").first, 3)

            d.mark("04_compare")
            # 3. 병원 간 비교
            d.click(nav("compare"))
            d.cap(None, "여러 병원을 골라 같은 연도의 재무 규모를 비교합니다", 0)
            for q in ["순천향대학교부속 천안병원", "순천향대학교 부속 서울병원", "순천향대학교부속부천병원"]:
                d.pick_hospital("compare-hosp-search", q)
                d.click(page.get_by_role("button", name="+ 추가"))
            d.click(page.locator("#cmp-hosp-setup button.btn-primary", has_text="비교"))
            d.wait(1.5)
            d.hl(page.locator("#cmp-chart-card"), 4)

            d.mark("05_year")
            # 4. 연도 간 비교
            d.click(page.locator(".cmp-mode-tab[data-mode='year']"))
            d.cap(None, "한 병원의 여러 연도를 골라 추세를 라인 차트로 봅니다", 0)
            d.pick_hospital("yr-hosp-search", HOSP)
            d.click(page.locator("#cmp-year-setup button.btn-primary", has_text="비교"))
            d.wait(1.5)
            d.hl(page.locator("#yr-chart-card"), 4)

            d.mark("06_diagnose")
            # 5. AI 재무진단
            d.click(nav("diagnose"))
            d.cap(None, "13개 핵심 재무비율을 상급종합병원 중앙값·승격/탈락 그룹과 3중 비교", 0)
            d.pick_hospital("diag-hosp-search", HOSP)
            d.click(page.get_by_role("button", name="비율·Gap 분석"))
            d.wait(3)
            d.hl(page.locator("#diagnose-results"), 4)
            page.mouse.wheel(0, 700)
            d.wait(2.5)
            d.cap(None, "위험·주의·양호 지표를 색으로 구분합니다", 3)
            d.mark("07_ai")
            d.cap(None, "생성형 AI(Gemini)에게 분석 결과를 전달해 원인과 처방을 받습니다", 0)
            d.click(page.locator("#btn-ai-diagnose"))
            page.locator("#ai-report-card").wait_for(state="visible", timeout=90000)
            d.wait(1.5)
            d.cap(None, "AI 진단 리포트: 원인 해석과 개선 방향 제시", 0)
            d.hl(page.locator("#ai-report-card"), 6)
            page.mouse.wheel(0, 500)
            d.wait(4)

            d.mark("08_outro")
            d.cap(None, "")
            d.card("메디게이지", "데이터로 읽는 병원 재무 건전성", 3)
            cdp.send("Page.stopScreencast")
            br.close()
    finally:
        server.kill()

    ff = imageio_ffmpeg.get_ffmpeg_exe()

    def encode(fr, out):
        lst = frames_dir / (out.stem + ".txt")
        with open(lst, "w", encoding="utf-8") as f:
            for i, (p, ts) in enumerate(fr):
                dur = (fr[i + 1][1] - ts) if i + 1 < len(fr) else 0.5
                f.write(f"file '{p.as_posix()}'\nduration {max(dur, 0.01):.4f}\n")
            f.write(f"file '{fr[-1][0].as_posix()}'\n")
        subprocess.run([ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-vf", f"fps=30,scale={W}:{H}:out_range=tv,format=yuv420p", "-c:v", "libx264", "-crf", "20",
                        "-movflags", "+faststart", "-an", str(out)], check=True)

    encode(frames, OUT)
    clips = OUT.parent / "clips"
    clips.mkdir(exist_ok=True)
    bounds = d.marks + [("end", len(frames))]
    for (name, a), (_, b) in zip(bounds, bounds[1:]):
        if b - a > 1:
            encode(frames[a:b], clips / f"{name}.mp4")
    print("완료:", OUT, f"({len(frames)} frames)")


if __name__ == "__main__":
    main()
