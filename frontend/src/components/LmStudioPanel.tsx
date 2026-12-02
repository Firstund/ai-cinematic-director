import { FormEvent, useEffect, useState } from "react";
import { ApiError, api, getLmStatus, getSettings } from "../api";
import type { LmStatus, Settings } from "../types";

export function LmStudioPanel() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [status, setStatus] = useState<LmStatus | null>(null);
  const [baseUrl, setBaseUrl] = useState("http://localhost:1234/v1");
  const [model, setModel] = useState("qwen/qwen3-vl-8b");
  const [testNote, setTestNote] = useState<string | null>(null);
  const [changeKey, setChangeKey] = useState(false);
  const [apiKey, setApiKey] = useState("");
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function refresh() {
    setBusy(true);
    setError(null);
    try {
      const [nextSettings, nextStatus] = await Promise.all([getSettings(), getLmStatus()]);
      setSettings(nextSettings);
      setBaseUrl(nextSettings.lm_studio_base_url);
      setModel(nextSettings.lm_studio_model || "qwen/qwen3-vl-8b");
      setStatus(nextStatus);
      if (!nextStatus.reachable) {
        setOpen(true);
      }
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "연결 상태를 읽지 못했습니다.");
      setOpen(true);
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    refresh().catch(() => undefined);
  }, []);

  async function onSave(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const body: { lm_studio_base_url: string; lm_studio_model: string; lm_studio_api_key?: string } = {
        lm_studio_base_url: baseUrl,
        lm_studio_model: model,
      };
      if (changeKey) {
        body.lm_studio_api_key = apiKey;
      }
      await api<Settings>("/api/settings", { method: "PUT", body: JSON.stringify(body) });
      setChangeKey(false);
      setApiKey("");
      await refresh();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "저장하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function useListedModel(modelId: string) {
    setBusy(true);
    setError(null);
    setTestNote(null);
    try {
      await api<Settings>("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ lm_studio_base_url: baseUrl, lm_studio_model: modelId }),
      });
      setModel(modelId);
      await refresh();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "모델을 저장하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function testModel() {
    setBusy(true);
    setError(null);
    setTestNote(null);
    try {
      await api<Settings>("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ lm_studio_base_url: baseUrl, lm_studio_model: model }),
      });
      const result = await api<{ ok: boolean; detail: string }>("/api/lmstudio/test", { method: "POST" });
      setTestNote(result.detail);
      await refresh();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "모델 시험에 실패했습니다.");
    } finally {
      setBusy(false);
    }
  }

  const tone = !status ? "wait" : !status.reachable ? "bad" : status.vision_model_loaded ? "good" : "warn";

  return (
    <section className={`lm lm-${tone}`} aria-live="polite">
      <div className="lm-summary">
        <div>
          <p className="eyebrow">LM Studio</p>
          <h2>{headline(status, busy)}</h2>
          <p className="lm-facts">{facts(status)}</p>
        </div>
        <div className="row">
          <button type="button" onClick={() => refresh()} disabled={busy}>
            다시 확인
          </button>
          <button type="button" onClick={() => setOpen((value) => !value)}>
            {open ? "설정 닫기" : "주소와 모델"}
          </button>
        </div>
      </div>
      {error ? <p className="banner bad">{error}</p> : null}
      {status?.notes.length ? (
        <ul className="notes">
          {status.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      ) : null}
      {showModelChoices(status) ? (
        <div className="row wrap">
          {(status?.model_choices ?? []).map((choice) => (
            <button key={choice.id} type="button" disabled={busy} onClick={() => useListedModel(choice.id)}>
              이 모델 쓰기 · {choice.id}
              {choice.loaded ? "" : " (로드 안 됨)"}
            </button>
          ))}
        </div>
      ) : null}
      {open ? (
        <div className="lm-body">
          <form className="stack" onSubmit={onSave}>
            <label>
              서버 주소
              <input value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} spellCheck={false} />
            </label>
            <label>
              모델 id
              <input value={model} onChange={(event) => setModel(event.target.value)} spellCheck={false} />
            </label>
            <p className="muted">
              이 PC에서 로드된 모델 id는 <code>qwen/qwen3-vl-8b</code> 입니다. 목록에 있는 id와 다르면 아래{" "}
              <strong>이 모델 쓰기</strong>를 누르세요. 품질은 이 화면이 보장하지 않습니다.
            </p>
            <p className="muted">
              기본값은 <code>http://localhost:1234/v1</code> 입니다. 토큰 상태:{" "}
              {settings?.api_key_mode === "custom" ? "입력해 둔 토큰을 씁니다." : "기본 자리표시자를 씁니다."}
            </p>
            <label className="check">
              <input type="checkbox" checked={changeKey} onChange={(event) => setChangeKey(event.target.checked)} />
              토큰 바꾸기
            </label>
            {changeKey ? (
              <label>
                API 토큰 (비워 두면 기본값)
                <input
                  type="password"
                  value={apiKey}
                  onChange={(event) => setApiKey(event.target.value)}
                  autoComplete="off"
                  placeholder="Require Authentication 을 켠 경우에만"
                />
              </label>
            ) : null}
            <div className="row">
              <button className="primary" type="submit" disabled={busy}>
                저장하고 다시 확인
              </button>
              <button type="button" disabled={busy} onClick={() => testModel()}>
                모델 시험
              </button>
            </div>
          </form>
          {testNote ? <p className="banner warn">{testNote}</p> : null}
          {status?.native_models.models.length ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>모델</th>
                    <th>형식</th>
                    <th>양자화</th>
                    <th>비전</th>
                    <th>로드</th>
                    <th>로드된 컨텍스트</th>
                    <th>최대 컨텍스트</th>
                  </tr>
                </thead>
                <tbody>
                  {status.native_models.models.map((model) => (
                    <tr key={model.key || model.display_name || "model"}>
                      <td>{model.display_name || model.key || "—"}</td>
                      <td>{model.format || "—"}</td>
                      <td>{model.quantization_name || "—"}</td>
                      <td>{yesNo(model.vision)}</td>
                      <td>{model.loaded ? "예" : "아니오"}</td>
                      <td>{model.context_length_exposed ? model.loaded_context_length : "—"}</td>
                      <td>{model.max_context_length ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
          {status ? (
            <p className="muted small">
              OpenAI 목록 HTTP {status.openai_models.http_status ?? "없음"} · REST 목록 HTTP{" "}
              {status.native_models.http_status ?? "없음"}
              {status.openai_models.ids.length ? ` · id: ${status.openai_models.ids.join(", ")}` : ""}
            </p>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

function showModelChoices(status: LmStatus | null): boolean {
  if (!status?.reachable || !status.model_choices?.length) {
    return false;
  }
  return status.model_exact !== true;
}

function headline(status: LmStatus | null, busy: boolean): string {
  if (!status) {
    return busy ? "확인하는 중…" : "아직 확인하지 않았습니다";
  }
  if (!status.reachable) {
    return "연결 안 됨";
  }
  if (status.auth_ok === false) {
    return "서버는 응답했지만 인증이 거절되었습니다";
  }
  if (status.vision_model_loaded) {
    return `연결됨 · 비전 모델 로드됨 (${status.selected_vision_model})`;
  }
  if (status.vision_model_loaded === false) {
    return "연결됨 · 비전 모델은 아직 로드되지 않음";
  }
  return "연결됨 · 비전 여부는 알 수 없음";
}

function facts(status: LmStatus | null): string {
  if (!status) {
    return "LM Studio Developer 서버를 켠 뒤 다시 확인을 누르세요.";
  }
  const model = status.configured_model ? `설정 모델 ${status.configured_model}. ` : "";
  if (!status.reachable) {
    return `${model}LM Studio를 켜고 Developer 탭에서 서버를 시작한 뒤 다시 확인하세요.`;
  }
  const listed =
    status.model_listed == null ? "" : status.model_listed ? "목록에 있습니다. " : "목록에 없습니다. ";
  if (status.model_context_exposed && status.model_context_length != null) {
    return `${model}${listed}이 모델의 로드된 컨텍스트 길이 ${status.model_context_length}.`;
  }
  if (status.context_length_exposed) {
    return `${model}${listed}로드된 컨텍스트 길이 ${status.loaded_context_length}. 이 값은 서버가 알려준 숫자입니다.`;
  }
  return `${model}${listed}로드된 컨텍스트 길이는 응답에 없어서 표시하지 않습니다.`;
}

function yesNo(value: boolean | null): string {
  if (value === true) return "예";
  if (value === false) return "아니오";
  return "—";
}
