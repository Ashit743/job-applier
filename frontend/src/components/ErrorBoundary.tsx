import React from 'react';
import { RefreshCw } from 'lucide-react';

interface ErrorBoundaryProps {
  children: React.ReactNode;
  resetKey?: string | number;
  label?: string;
}

interface ErrorBoundaryState {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends React.Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false, message: '' };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      message: error?.message || 'An unexpected error occurred while rendering this view.',
    };
  }

  componentDidUpdate(prevProps: ErrorBoundaryProps): void {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false, message: '' });
    }
  }

  handleRetry = (): void => {
    this.setState({ hasError: false, message: '' });
  };

  render(): React.ReactNode {
    if (this.state.hasError) {
      return (
        <div className="rd-card" role="alert" style={{ maxWidth: 560, margin: '24px auto' }}>
          <h2 style={{ margin: '0 0 8px', fontSize: 16, fontWeight: 600 }}>
            {this.props.label ? `Could not load ${this.props.label}` : 'Something went wrong'}
          </h2>
          <p className="muted" style={{ margin: '0 0 16px', fontSize: 13 }}>
            {this.state.message}
          </p>
          <button type="button" className="btn btn-primary btn-sm" onClick={this.handleRetry}>
            <RefreshCw size={14} aria-hidden="true" /> Retry
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
