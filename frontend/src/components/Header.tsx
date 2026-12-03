import { useLocation } from "react-router-dom";

const TITLES: Record<string, string> = {
  "/": "Air Quality Overview",
  "/monitoring": "Live Monitoring",
  "/map": "Lahore Map",
  "/history": "Historical Data",
  "/assistant": "Smog Assistant",
  "/about": "About",
};

const Header = () => {
  const { pathname } = useLocation();

  return (
    <header className="header">
      <div>
        <h1>{TITLES[pathname] ?? "Air Quality Overview"}</h1>
        <p>Lahore, Pakistan</p>
      </div>

      <div className="header-date">
        Air Quality Monitoring
      </div>
    </header>
  );
};

export default Header;
