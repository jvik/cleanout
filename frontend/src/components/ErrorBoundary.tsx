import { Component, type ReactNode } from "react";

/** A mistake in the page would otherwise leave it blank. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  override state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  override render() {
    if (!this.state.error) return this.props.children;
    return (
      <main className="empty" role="alert">
        <h1>Something went wrong in the page</h1>
        <p>A delete that has started goes on by itself. Reload the page to see how it went.</p>
        <p>
          <code>{this.state.error.message}</code>
        </p>
        <p>
          <button type="button" onClick={() => window.location.reload()}>
            Reload
          </button>
        </p>
      </main>
    );
  }
}
