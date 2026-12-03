// Model figures below come from ml/models/learning_alliance_v2_metadata.json.
// backend/tests/test_about_page.py fails if they stop matching it.

const SENSORS = [
  { area: "Gulberg III", sensor: "CERP Office (nearest sensor, used as a proxy)", provider: "Hawanama AirVisual" },
  { area: "DHA", sensor: "Learning Alliance Intl. DHA (used by the forecast)", provider: "AirGradient Open Air" },
  { area: "Johar Town", sensor: "Johar Town B LHE", provider: "Hawanama AirVisual" },
  { area: "Model Town", sensor: "Model Town", provider: "AirGradient Open Air" },
  { area: "Walled City", sensor: "Civil Secretariat (about 2 km away, used as a proxy)", provider: "AirGradient Open Air" },
];

const About = () => {
  return (
    <div className="about-page">
      <h2>About Lahore Smog Forecaster</h2>

      <p className="about-intro">
        Lahore Smog Forecaster tracks fine-particle pollution (PM2.5) across
        Lahore from live sensor readings, keeps an hourly history in a database,
        and makes an experimental 24-hour forecast for one sensor. It is a
        personal software and machine learning project, not an official air
        quality service.
      </p>

      <section>
        <h3>Where the data comes from</h3>
        <p>
          Readings come from <strong>OpenAQ</strong>, an open air quality data
          platform. A collector fetches every sensor below each hour and stores
          the readings in PostgreSQL, re-checking the previous 48 hours because
          OpenAQ often publishes readings late. Readings are checked for valid
          values, units and timestamps before they are stored.
        </p>
        <ul>
          {SENSORS.map((s) => (
            <li key={s.area}>
              <strong>{s.area}</strong>: {s.sensor} · low-cost sensor ({s.provider})
            </li>
          ))}
        </ul>
        <p>
          All five are low-cost sensors, not reference-grade monitors, so their
          readings are less precise than official stations. Old data is never
          shown as current: the map and monitoring pages mark a reading stale
          after 48 hours, and the forecast is withheld if the latest reading is
          more than 6 hours old.
        </p>
      </section>

      <section>
        <h3>The forecast and how accurate it is</h3>
        <p>
          A random forest model predicts PM2.5 24 hours ahead at the Learning
          Alliance (DHA) sensor, from that sensor's recent readings and the time
          of day, week and year. It was compared with a simple baseline that
          assumes the level in 24 hours will equal the level now (persistence).
        </p>
        <ul>
          <li>
            On held-out data it had not seen (September to November 2026), its
            average error was <strong>38.32 µg/m³</strong>, against{" "}
            <strong>39.22 µg/m³</strong> for the baseline: about{" "}
            <strong>2.3% better</strong>.
          </li>
          <li>
            It beat the baseline in <strong>2 of 3</strong> test months, and
            struggled during November's heaviest smog.
          </li>
          <li>
            In earlier walk-forward checks on training data it was 8.26% better
            than the baseline overall.
          </li>
          <li>
            <strong>48- and 72-hour forecasts are not shown.</strong> Those
            models did not beat the baseline on held-out data, so the app
            reports them as unavailable instead of showing a number.
          </li>
        </ul>
      </section>

      <section>
        <h3>The smog assistant</h3>
        <p>
          The assistant answers questions from this project's own data. Code
          collects the facts (current readings with their times, the last 7
          days, the forecast and why a horizon is unavailable, the model's
          evaluation), and a language model running locally through Ollama
          words a short answer. Every number in the answer is checked against
          those facts; if any is not found, or the local model isn't running,
          the answer is given directly from the data instead. Health questions
          are always answered from the data without the language model.
        </p>
      </section>

      <section>
        <h3>Limitations</h3>
        <ul>
          <li>
            The forecast uses one low-cost sensor. It is not a citywide
            prediction.
          </li>
          <li>
            Weather (wind, rain, humidity, temperature) is not used yet, and it
            strongly affects smog.
          </li>
          <li>Expect forecast errors of tens of µg/m³.</li>
          <li>
            Nothing here is medical or public-health advice. Follow official
            advisories when deciding how to protect yourself.
          </li>
        </ul>
      </section>

      <section>
        <h3>Technology Stack</h3>
        <div className="technology-list">
          <span>React</span>
          <span>TypeScript</span>
          <span>Vite</span>
          <span>Recharts</span>
          <span>Leaflet</span>
          <span>FastAPI</span>
          <span>Python</span>
          <span>PostgreSQL</span>
          <span>pandas</span>
          <span>scikit-learn</span>
          <span>OpenAQ API</span>
          <span>Ollama</span>
          <span>Vitest</span>
          <span>GitHub Actions</span>
        </div>
      </section>
    </div>
  );
};

export default About;
