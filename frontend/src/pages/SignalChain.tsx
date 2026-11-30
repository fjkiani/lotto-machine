import { SignalChainView } from '../components/signal-chain/SignalChainView';
import { CompactRegimeStatusBanner } from '../components/signals/CompactRegimeStatusBanner';

export function SignalChain() {
  return (
    <>
      <CompactRegimeStatusBanner className="brief-regime-spine" />
      <SignalChainView />
    </>
  );
}
