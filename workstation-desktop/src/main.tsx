import React from "react";
import ReactDOM from "react-dom/client";

import App from "./App";
import "./styles.css";

class WorkstationErrorBoundary extends React.Component<
  React.PropsWithChildren,
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error("WORKSTATION_RENDER_ERROR", error, info.componentStack);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <main className="flex min-h-screen items-center justify-center bg-canvas p-6 text-ink">
        <section className="w-full max-w-xl rounded-workstation border border-critical/50 bg-panel p-7">
          <p className="text-lg font-semibold">当前病例页面未能正常显示</p>
          <p className="mt-3 text-sm leading-6 text-muted">
            已阻止故障扩散，病例资料不会因此删除。请重新加载工作站；如果再次出现，可在“智能服务”中打开本地日志目录。
          </p>
          <button
            type="button"
            className="mt-5 h-10 rounded-workstation border border-line-strong bg-panel-muted px-4 text-sm font-medium text-ink hover:border-ai"
            onClick={() => window.location.reload()}
          >
            重新加载工作站
          </button>
        </section>
      </main>
    );
  }
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <WorkstationErrorBoundary>
      <App />
    </WorkstationErrorBoundary>
  </React.StrictMode>
);
