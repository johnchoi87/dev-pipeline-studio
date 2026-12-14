import { isValidElement, useEffect, useRef, useState, type ReactElement, type ReactNode } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { AlertTriangle, Code2, Maximize2, Minimize2, MonitorSmartphone, Workflow } from 'lucide-react';

/**
 * 산출물 Markdown 렌더러.
 * - ```mermaid  → 다이어그램 (mermaid, securityLevel strict, 필요할 때만 불러옴)
 * - ```mockup   → 화면 시안 (sandbox iframe: 스크립트·외부 리소스 차단)
 */
export function MarkdownView({ children }: { children: string }) {
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={COMPONENTS}>
      {children}
    </ReactMarkdown>
  );
}

const DRAWING = /\blanguage-(mermaid|mockup)\b/;

const COMPONENTS: Components = {
  // 그림 블록은 어두운 <pre> 상자 없이 그대로 보여 준다
  pre({ node: _node, children, ...rest }) {
    const child = Array.isArray(children) ? children[0] : children;
    if (isValidElement(child) && DRAWING.test(String((child as ReactElement<{ className?: string }>).props.className ?? '')))
      return <>{children}</>;
    return <pre {...rest}>{children}</pre>;
  },
  code({ node: _node, className, children, ...rest }) {
    const lang = DRAWING.exec(className ?? '')?.[1];
    const text = String(children ?? '').replace(/\n$/, '');
    if (lang === 'mermaid') return <MermaidDiagram code={text} />;
    if (lang === 'mockup') return <MockupFrame html={text} />;
    return (
      <code className={className} {...rest}>
        {children}
      </code>
    );
  },
};

function DrawingFrame({
  icon,
  label,
  actions,
  children,
}: {
  icon: ReactNode;
  label: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <figure className="not-prose my-3 overflow-hidden rounded-lg border border-slate-200 bg-white">
      <figcaption className="flex flex-wrap items-center gap-2 border-b border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-600">
        {icon}
        <span className="flex-1">{label}</span>
        {actions}
      </figcaption>
      {children}
    </figure>
  );
}

function ToggleButton({ on, onClick, children }: { on: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={on}
      className={`inline-flex h-6 items-center gap-1 rounded-md border px-2 font-medium ${on ? 'border-slate-800 bg-slate-800 text-white' : 'border-slate-300 bg-white hover:bg-slate-100'}`}
    >
      {children}
    </button>
  );
}

// ── Mermaid ────────────────────────────────────────────────
type MermaidApi = typeof import('mermaid').default;
let mermaidReady: Promise<MermaidApi> | null = null;
let diagramSeq = 0;

function loadMermaid(): Promise<MermaidApi> {
  mermaidReady ??= import('mermaid').then(({ default: m }) => {
    m.initialize({
      startOnLoad: false,
      securityLevel: 'strict',
      theme: 'neutral',
      fontFamily: 'Inter, "Noto Sans KR", sans-serif',
      flowchart: { htmlLabels: true },
    });
    return m;
  });
  return mermaidReady;
}

const KIND_LABELS: Record<string, string> = {
  flowchart: '시스템 구성도',
  graph: '시스템 구성도',
  sequenceDiagram: '시퀀스 다이어그램',
  classDiagram: '클래스 다이어그램',
  erDiagram: 'ER 다이어그램',
  stateDiagram: '상태 다이어그램',
  'stateDiagram-v2': '상태 다이어그램',
};

function MermaidDiagram({ code }: { code: string }) {
  const [svg, setSvg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showCode, setShowCode] = useState(false);
  const kind = code.split('\n').map((l) => l.trim()).find((l) => l && !l.startsWith('%%'))?.split(/\s+/)[0] ?? '';

  useEffect(() => {
    let alive = true;
    const id = `mmd-${++diagramSeq}`;
    setSvg(null);
    setError(null);
    loadMermaid()
      .then((m) => m.render(id, code))
      .then(({ svg }) => alive && setSvg(svg))
      .catch((e: unknown) => {
        document.getElementById(`d${id}`)?.remove(); // 실패 시 mermaid 가 남기는 임시 요소 정리
        if (alive) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      alive = false;
    };
  }, [code]);

  return (
    <DrawingFrame
      icon={<Workflow className="size-3.5" aria-hidden />}
      label={KIND_LABELS[kind] ?? '다이어그램'}
      actions={
        <ToggleButton on={showCode} onClick={() => setShowCode((v) => !v)}>
          <Code2 className="size-3" aria-hidden /> 코드
        </ToggleButton>
      }
    >
      {error && (
        <p role="alert" className="flex items-start gap-1.5 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          다이어그램을 그리지 못했습니다 (문법 오류). 아래 코드를 확인하세요. {error.split('\n')[0]}
        </p>
      )}
      {!error && !svg && <p className="px-3 py-6 text-center text-xs text-slate-500">다이어그램을 그리는 중…</p>}
      {svg && !error && (
        // mermaid securityLevel 'strict' 가 SVG 를 정리(sanitize)한 결과
        <div className="mermaid-svg overflow-x-auto p-3 [&_svg]:mx-auto [&_svg]:h-auto [&_svg]:max-w-full" dangerouslySetInnerHTML={{ __html: svg }} />
      )}
      {(showCode || error) && (
        <pre className="m-0 max-h-72 overflow-auto rounded-none border-t border-slate-200 bg-[#111418] p-3 font-mono text-xs text-slate-200">{code}</pre>
      )}
    </DrawingFrame>
  );
}

// ── 화면 시안 ───────────────────────────────────────────────
const MOCKUP_CSP =
  "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; form-action 'none'; base-uri 'none'";
const CSP_META = `<meta http-equiv="Content-Security-Policy" content="${MOCKUP_CSP}">`;
const MOCKUP_WIDTH = 1280;

/** 시안 HTML 을 CSP 가 걸린 문서로 감싼다. 완전한 문서면 <head> 맨 앞에 CSP 를 넣는다. */
export function mockupDocument(html: string): string {
  if (/<html[\s>]/i.test(html)) {
    if (/<head[^>]*>/i.test(html)) return html.replace(/<head[^>]*>/i, (m) => `${m}${CSP_META}`);
    return html.replace(/<html[^>]*>/i, (m) => `${m}<head>${CSP_META}</head>`);
  }
  return `<!doctype html><html><head><meta charset="utf-8">${CSP_META}<style>html,body{margin:0}</style></head><body>${html}</body></html>`;
}

function MockupFrame({ html }: { html: string }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(360);
  const [boxWidth, setBoxWidth] = useState(MOCKUP_WIDTH);
  const [actual, setActual] = useState(false);
  const [showCode, setShowCode] = useState(false);
  const title = /<!--\s*(?:화면|title)\s*:\s*(.*?)\s*-->/i.exec(html)?.[1];
  // 시안은 항상 1280px 폭으로 그리고, '폭에 맞춤'이면 상자 폭에 맞게 줄여 보여 준다 (안쪽 스크롤 없음).
  const scale = actual ? 1 : Math.min(1, boxWidth / MOCKUP_WIDTH);

  function measure() {
    // sandbox 에 allow-scripts 가 없어 시안 안에서는 어떤 스크립트도 실행되지 않는다.
    // allow-same-origin 은 높이를 재기 위해서만 둔다.
    // documentElement.scrollHeight 는 iframe 높이 밑으로 줄지 않고, 절대 위치 요소(펼친 드롭다운 등)는
    // 부모 높이에 잡히지 않으므로 모든 요소의 아래쪽 끝을 잰다.
    const body = frame.current?.contentDocument?.body;
    if (!body) return;
    let bottom = Math.max(body.scrollHeight, body.getBoundingClientRect().bottom);
    for (const el of body.querySelectorAll('*')) bottom = Math.max(bottom, el.getBoundingClientRect().bottom);
    setHeight(Math.min(Math.max(Math.ceil(bottom), 80), 2400));
  }

  useEffect(() => {
    const t = setTimeout(measure, 50);
    return () => clearTimeout(t);
  }, [html]);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setBoxWidth(entry.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  return (
    <DrawingFrame
      icon={<MonitorSmartphone className="size-3.5" aria-hidden />}
      label={title ? `화면 시안 · ${title}` : '화면 시안'}
      actions={
        <>
          <ToggleButton on={actual} onClick={() => setActual((v) => !v)}>
            {actual ? <Minimize2 className="size-3" aria-hidden /> : <Maximize2 className="size-3" aria-hidden />}
            {actual ? '폭에 맞춤' : `실제 크기 (${MOCKUP_WIDTH}px)`}
          </ToggleButton>
          <ToggleButton on={showCode} onClick={() => setShowCode((v) => !v)}>
            <Code2 className="size-3" aria-hidden /> HTML
          </ToggleButton>
        </>
      }
    >
      {/* 폭에 맞춤: iframe 을 흐름 밖(absolute)에 두어 1280px 가 상자 폭을 밀어내지 않게 한다 */}
      <div
        ref={box}
        className={`relative w-full min-w-0 ${actual ? 'overflow-x-auto' : 'overflow-hidden [&>iframe]:absolute [&>iframe]:left-0 [&>iframe]:top-0'}`}
        style={{ height: actual ? undefined : height * scale }}
      >
        <iframe
          ref={frame}
          title={title ? `화면 시안: ${title}` : '화면 시안'}
          sandbox="allow-same-origin"
          referrerPolicy="no-referrer"
          scrolling="no"
          srcDoc={mockupDocument(html)}
          onLoad={measure}
          style={{ height, width: MOCKUP_WIDTH, transform: `scale(${scale})`, transformOrigin: '0 0' }}
          className="block border-0 bg-white"
        />
      </div>
      {showCode && (
        <pre className="m-0 max-h-72 overflow-auto rounded-none border-t border-slate-200 bg-[#111418] p-3 font-mono text-xs text-slate-200">{html}</pre>
      )}
    </DrawingFrame>
  );
}
