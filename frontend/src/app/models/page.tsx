"use client";

import { useEffect, useState } from "react";
import { answersFrom } from "@/components/ai-key";
import type { AiSetup } from "@/lib/api";
import { useSession } from "@/lib/session";
import { useAction } from "@/lib/use-action";

export default function Models() {
  const { state, status, call } = useSession();
  const [setup, setSetup] = useState<AiSetup | null>(null);
  const [unavailable, setUnavailable] = useState(false);

  // The server can drop a key by itself, so ask again when the session says it changed.
  const { provider, model, problem } = state.ai;
  useEffect(() => {
    if (status !== "ready") return;
    let current = true;
    call<AiSetup>("/sandbox/ai").then(
      (found) => {
        if (current) setSetup(found);
      },
      () => {
        if (current) setUnavailable(true);
      },
    );
    return () => {
      current = false;
    };
  }, [call, status, provider, model]);

  const connected = setup?.connected;
  return (
    <div className="models">
      <div className="intro">
        <h1>Choose the model that answers</h1>
        <p>
          Connect your own key and pick a model. It diagnoses failed deploys and answers your questions. Your provider
          bills you for what you use, and this site pays nothing.
        </p>
      </div>
      {status === "ready" && (
        <p className="now" role="status">
          <strong>Now:</strong> {answersFrom(state.ai)}
        </p>
      )}
      {problem && (
        <p role="alert" className="problem">
          {problem} Built-in rules were used instead.
        </p>
      )}
      {!setup && unavailable && <p>This server does not take visitors&apos; keys at the moment.</p>}
      {setup && (connected ? <ChooseModel key={connected.name} connected={connected} onChange={setSetup} /> : <Connect providers={setup.providers} onChange={setSetup} />)}
      <h2>What happens to your key</h2>
      <p>
        It goes to this site&apos;s server, which passes it to the provider you chose and to nobody else. The server keeps
        it in memory for this sandbox only. It is never written to the database, the logs or this browser, and it is
        dropped after an hour without use. <strong>Start over</strong> removes it at once.
      </p>
      <p>For extra safety, make a key just for this site, give it a low spending limit, and delete it when you are done.</p>
    </div>
  );
}

function Connect({ providers, onChange }: { providers: AiSetup["providers"]; onChange: (setup: AiSetup) => void }) {
  const { call } = useSession();
  const { busy, error, run } = useAction();
  const [id, setId] = useState(providers[0].id);
  const [key, setKey] = useState("");
  const [address, setAddress] = useState("");
  const [tried, setTried] = useState("");
  const chosen = providers.find((p) => p.id === id)!;

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        setTried(id);
        void run(async () => onChange(await call<AiSetup>("/sandbox/ai/key", { provider: id, key, base_url: address })));
      }}
    >
      <fieldset>
        <legend>Provider</legend>
        <div className="choices">
          {providers.map((p) => (
            <label key={p.id}>
              <input
                type="radio"
                name="provider"
                checked={p.id === id}
                onChange={() => {
                  setId(p.id);
                  setKey(""); // a key must never go to a provider it was not typed for
                }}
              />
              {p.name}
            </label>
          ))}
        </div>
      </fieldset>
      {id === "custom" && (
        <label>
          Address of the service
          <input
            type="url"
            required
            maxLength={300}
            placeholder="https://api.example.com/v1"
            value={address}
            onChange={(event) => setAddress(event.target.value)}
            aria-describedby="address-help"
          />
          <span className="hint" id="address-help">
            It must be public, use https and speak OpenAI&apos;s chat format. Mistral, DeepSeek and Together do, for example.
          </span>
        </label>
      )}
      <label>
        API key
        <input
          type="password"
          autoComplete="off"
          spellCheck={false}
          required
          maxLength={500}
          value={key}
          onChange={(event) => setKey(event.target.value)}
        />
        {chosen.key_url && (
          <span className="hint">
            <a href={chosen.key_url} target="_blank" rel="noreferrer">
              Get a key from {chosen.name}
            </a>
          </span>
        )}
      </label>
      <button className="primary" disabled={busy}>
        {busy ? "Checking the key…" : "Connect"}
      </button>
      {error && tried === id && (
        <p role="alert" className="problem">
          {error}
        </p>
      )}
    </form>
  );
}

function ChooseModel({ connected, onChange }: { connected: NonNullable<AiSetup["connected"]>; onChange: (setup: AiSetup) => void }) {
  const { call } = useSession();
  const { busy, error, run } = useAction();
  const { models, name } = connected;
  const [model, setModel] = useState(connected.model ?? models[0] ?? "");
  const inUse = model === connected.model;

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void run(async () => onChange(await call<AiSetup>("/sandbox/ai/model", { model })));
      }}
    >
      <label>
        {name} model
        {models.length > 0 ? (
          <select value={model} onChange={(event) => setModel(event.target.value)} aria-describedby="model-help">
            {models.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
        ) : (
          <input required maxLength={150} value={model} onChange={(event) => setModel(event.target.value)} aria-describedby="model-help" />
        )}
        <span className="hint" id="model-help">
          {models.length > 0
            ? `Your key can use ${models.length} chat ${models.length === 1 ? "model" : "models"}.`
            : "This service does not list its models. Type the name of one."}{" "}
          Choosing one sends it a very short test question.
        </span>
      </label>
      <div className="buttons">
        <button className="primary" disabled={busy || inUse || !model}>
          {busy ? "Testing the model…" : inUse ? "In use" : "Use this model"}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => void run(async () => {
            await call("/sandbox/ai/remove", {});
            onChange(await call<AiSetup>("/sandbox/ai"));
          })}
        >
          Remove my key
        </button>
      </div>
      {error && (
        <p role="alert" className="problem">
          {error}
        </p>
      )}
    </form>
  );
}
