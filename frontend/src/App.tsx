import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { NavBar } from './components/NavBar';
import { GlobalPulseBar } from './components/GlobalPulseBar';
import { TodaysBrief } from './pages/TodaysBrief';
import { Dashboard } from './pages/Dashboard';
import { AgentX } from './pages/AgentX';
import { Feds } from './pages/Feds';
import { Politicians } from './pages/Politicians';
import { Exploit } from './pages/Exploit';
import { Signals } from './pages/Signals';
import { DarkPool } from './pages/DarkPool';
import { AXLFIIntel } from './pages/AXLFIIntel';
import { Gamma } from './pages/Gamma';
import { Squeeze } from './pages/Squeeze';
import { Options } from './pages/Options';
import { LiveSession } from './pages/LiveSession';
import { SignalChain } from './pages/SignalChain';
import './index.css';

function App() {
  return (
    <BrowserRouter>
      <div className="min-h-screen bg-bg-primary">
        <NavBar />
        <GlobalPulseBar />
        <main className="p-6">
          <Routes>
            <Route path="/" element={<TodaysBrief />} />
            <Route path="/dashboard" element={<Dashboard />} />
            <Route path="/agent-x" element={<AgentX />} />
            <Route path="/signals" element={<Signals />} />
            <Route path="/feds" element={<Feds />} />
            <Route path="/politicians" element={<Politicians />} />
            <Route path="/exploit" element={<Exploit />} />
            <Route path="/darkpool" element={<DarkPool />} />
            <Route path="/axlfi" element={<AXLFIIntel />} />
            <Route path="/gamma" element={<Gamma />} />
            <Route path="/squeeze" element={<Squeeze />} />
            <Route path="/options" element={<Options />} />
            <Route path="/live" element={<LiveSession />} />
            <Route path="/signal-chain" element={<SignalChain />} />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  );
}

export default App;
