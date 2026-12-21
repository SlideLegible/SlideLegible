import { useRef, useState, type DragEvent } from "react";
import type { Capabilities, PolicyName } from "../api";
import { useI18n } from "../i18n";
import { allowsSoften, ModePicker } from "./ModePicker";

interface Props {
  caps: Capabilities | null | undefined;
  onAnalyze: (file: File, policy: PolicyName, soften: boolean) => void;
}

export function UploadPanel({ caps, onAnalyze }: Props) {
  const { t } = useI18n();
  const [file, setFile] = useState<File | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [policy, setPolicy] = useState<PolicyName>("comfortable");
  const [soften, setSoften] = useState(false);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const choose = (candidate: File | undefined) => {
    if (!candidate) return;
    if (!candidate.name.toLowerCase().endsWith(".pptx")) {
      setProblem(t("upload.wrongType"));
      setFile(null);
      return;
    }
    const max = caps?.limits?.max_file_bytes;
    if (max !== undefined && candidate.size > max) {
      const mb = (bytes: number) => (bytes / 1048576).toFixed(bytes < 10485760 ? 1 : 0);
      setProblem(t("upload.tooLarge", { size: mb(candidate.size), max: mb(max) }));
      setFile(null);
      return;
    }
    setProblem(null);
    setFile(candidate);
  };

  const onDrop = (event: DragEvent<HTMLButtonElement>) => {
    event.preventDefault();
    setDragging(false);
    choose(event.dataTransfer.files[0]);
  };

  return (
    <section className="upload" aria-labelledby="upload-title">
      <div className="upload-intro">
        <h1 id="upload-title">{t("upload.title")}</h1>
        <p>{t("upload.intro")}</p>
        <ContrastDemo />
      </div>

      <form
        className="panel upload-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (file) onAnalyze(file, policy, soften && allowsSoften(caps, policy));
        }}
      >
        <button
          type="button"
          className={`dropzone${dragging ? " dragging" : ""}${file ? " has-file" : ""}`}
          onClick={() => input.current?.click()}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          {file ? t("upload.selected", { name: file.name }) : t("upload.drop")}
        </button>
        <input
          ref={input}
          type="file"
          accept=".pptx,application/vnd.openxmlformats-officedocument.presentationml.presentation"
          className="visually-hidden"
          tabIndex={-1}
          onChange={(e) => choose(e.target.files?.[0])}
        />
        {problem && (
          <p className="field-error" role="alert">
            {problem}
          </p>
        )}

        <ModePicker
          caps={caps}
          policy={policy}
          soften={soften}
          onPolicy={setPolicy}
          onSoften={setSoften}
        />

        {caps !== undefined && (
          <p className={`renderer-line${caps?.renderer ? "" : " warn"}`} role="status">
            {caps?.renderer
              ? t("renderer.ok", {
                  name: `${caps.renderer.name}${caps.renderer.version ? ` (${caps.renderer.version})` : ""}`,
                })
              : t("renderer.missing")}
          </p>
        )}

        <button type="submit" className="primary" disabled={!file}>
          {t("analyze.button")}
        </button>
        <p className="privacy">
          {caps?.limits
            ? t("upload.privacyKeep", { n: caps.limits.keep_uploads })
            : t("upload.privacy")}
        </p>
      </form>
    </section>
  );
}

/** The product's idea in one picture: the same words before and after correction. */
function ContrastDemo() {
  const { lang } = useI18n();
  const text = lang === "zh-TW" ? "深藍底配深藍字" : "Navy on navy";
  return (
    <div className="demo" aria-hidden="true">
      <span className="demo-chip" style={{ background: "#2E3B4E", color: "#4A5A75" }}>
        {text}
        <small>1.63:1</small>
      </span>
      <span className="demo-chip" style={{ background: "#2E3B4E", color: "#AFC2E1" }}>
        {text}
        <small>6.28:1</small>
      </span>
    </div>
  );
}
