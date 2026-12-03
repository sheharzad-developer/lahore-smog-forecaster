import { useState, type FormEvent } from "react";

import ErrorMessage from "../components/ErrorMessage";
import { askAssistant, getApiErrorMessage, type AssistantAnswer } from "../services/api";

const SUGGESTIONS = [
  "What is the current PM2.5 reading in Gulberg?",
  "Which monitored station has the highest reading?",
  "How has pollution changed over the last seven days?",
  "What does the available forecast indicate?",
  "Why is the 72-hour forecast unavailable?",
  "What does PM2.5 mean?",
  "What factors contribute to smog?",
  "How should I interpret the forecast's limitations?",
];

const Assistant = () => {
  const [question, setQuestion] = useState("");
  const [answers, setAnswers] = useState<AssistantAnswer[]>([]);
  const [pending, setPending] = useState<string | null>(null);
  const [error, setError] = useState<{ question: string; message: string } | null>(null);

  const ask = (text: string) => {
    const trimmed = text.trim();
    if (trimmed.length < 2 || pending) return;
    setPending(trimmed);
    setError(null);
    askAssistant(trimmed)
      .then((result) => {
        setAnswers((previous) => [result, ...previous]);
        setQuestion("");
      })
      .catch((err) => setError({ question: trimmed, message: getApiErrorMessage(err) }))
      .finally(() => setPending(null));
  };

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    ask(question);
  };

  return (
    <div className="assistant-page">
      <h2>Ask about Lahore's air</h2>
      <p>
        Answers come only from this project's data: the stored OpenAQ readings, the
        experimental 24-hour forecast and its evaluation. A local language model
        (Ollama) words the answer, and every number it uses is checked against the
        data; if it can't be verified, the answer is given directly from the data
        instead. Nothing is sent to an outside service.
      </p>

      <div className="assistant-suggestions">
        {SUGGESTIONS.map((suggestion) => (
          <button
            key={suggestion}
            type="button"
            onClick={() => ask(suggestion)}
            disabled={pending !== null}
          >
            {suggestion}
          </button>
        ))}
      </div>

      <form className="assistant-form" onSubmit={onSubmit}>
        <input
          type="text"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          placeholder="Ask a question about PM2.5 in Lahore"
          maxLength={500}
          aria-label="Your question"
        />
        <button type="submit" disabled={pending !== null || question.trim().length < 2}>
          {pending ? "Asking..." : "Ask"}
        </button>
      </form>

      {pending && (
        <p className="assistant-thinking" role="status">
          Looking at the data for “{pending}”... the first answer can take up to a
          minute while the local model loads.
        </p>
      )}

      {error && (
        <ErrorMessage
          message={`Couldn't answer “${error.question}”: ${error.message}`}
          onRetry={() => ask(error.question)}
        />
      )}

      <ul className="assistant-answers">
        {answers.map((item, index) => (
          <li key={`${item.question}-${answers.length - index}`} className="assistant-answer">
            <div className="assistant-question">{item.question}</div>
            <div className="assistant-text">{item.answer}</div>

            <div className="assistant-meta">
              {item.method === "local_model" ? (
                <span className="sensor-status sensor-status-fresh">
                  Checked against the data · {item.model}
                </span>
              ) : (
                <span className="sensor-status sensor-status-delayed">
                  Answered directly from the data
                </span>
              )}
              {item.note && <span>{item.note}</span>}
              <span>Data gathered {item.facts_gathered_at}</span>
            </div>

            <ul className="assistant-sources">
              {item.sources.map((source) => (
                <li key={source.label}>
                  {source.label}
                  {source.as_of && ` · newest ${source.as_of}`}
                </li>
              ))}
            </ul>

            <div className="assistant-disclaimer">{item.disclaimer}</div>
          </li>
        ))}
      </ul>
    </div>
  );
};

export default Assistant;
