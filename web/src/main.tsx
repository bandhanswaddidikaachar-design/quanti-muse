import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { markDesktopShell } from "./desktop";
import { applyLang, ensureLocaleLoaded } from "./i18n";
import { StoreProvider } from "./store";
import { applyTheme } from "./theme";
import "./index.css";

applyLang();
applyTheme();
markDesktopShell();

// zh-CN is a separate chunk now: for a Chinese device load it BEFORE the first
// render so nothing flashes English; everyone else resolves at once.
void ensureLocaleLoaded().finally(() => {
  ReactDOM.createRoot(document.getElementById("root")!).render(
    <React.StrictMode>
      <StoreProvider>
        <App />
      </StoreProvider>
    </React.StrictMode>,
  );
});
