/**
 * KillChainDashboard — Orchestrator (slim)
 *
 * Data:  killchainApi.monitor() → /kill-chain  (60s polling)
 * UI:    Composed entirely from /src/components/killchain/
 */

import { useState, useEffect, useCallback } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { AlertTriangle, Bot } from 'lucide-react';
import { killchainApi, API_URL } from '../../lib/api';
import { useOracle } from '../../hooks/useOracle';
import {
  KillChainHeader,
  ConfluenceCard,
  PnlWidget,
  SignalLog,
  CpiBanner,
  AiBriefingPanel,
} from '../killchain';
import { RegimeGateBadge, type RegimeGate } from '../signals/RegimeGateBadge';
import type { MonitorResponse, KillChainData, AiBriefingItem, KillChainScanParity } from '../killchain';

const EMPTY_KC: KillChainData = {
  score: 0,
  verdict: 'WAITING',
  direction: 'MIXED',
  confluence: 'WAITING',
  triggered_count: 0,
  armed: false,
  bullish_points: 0,
  bearish_points: 0,
  layer_1: { name: 'COT Divergence', triggered: false, value: 0, unit: 'Specs Net', signal: 'NEUTRAL' },
  layer_2: { name: 'GEX Regime', triggered: false, value: 0, unit: 'GEX $M', signal: 'NEUTRAL' },
  layer_3: { name: 'DVR', triggered: false, value: 0, unit: 'Short Vol %', signal: 'WAITING' },
  position: { entry_price: 0, current_pnl: 0, activated_at: null },
};

const LAYERS = [
  { title: 'Layer 1: COT Divergence', key: 'layer_1' as const },
  { title: 'Layer 2: GEX Regime',     key: 'layer_2' as const },
  { title: 'Layer 3: Sell Volume (DVR)', key: 'layer_3' as const },
];

const KC_ANALYZE_URL = `${API_URL}/oracle/analyze`;

export function KillChainDashboard() {
  const [data, setData]               = useState<MonitorResponse | null>(null);
  const [scanParity, setScanParity]   = useState<KillChainScanParity | null>(null);
  const [loading, setLoading]         = useState(true);
  const [error, setError]             = useState<string | null>(null);
  const [lastRefresh, setLastRefresh] = useState<Date | null>(null);
  const [brief, setBrief]             = useState<AiBriefingItem | null>(null);

  const oracle = useOracle();

  const [staticAnalysis, setStaticAnalysis] = useState<string | null>(null);
  const [staticLoading, setStaticLoading]   = useState(true);
  const [staticRegimeGate, setStaticRegimeGate] = useState<RegimeGate | null>(null);
  const [vetoedOriginalAction, setVetoedOriginalAction] = useState<string | null>(null);

  useEffect(() => {
    if (!data) return;
    if (oracle.loading) return;

    setStaticLoading(true);

    const run = async () => {
      // PATH 1: Unified oracle sections
      if (oracle.risk_level !== 'UNKNOWN' && oracle.sections.kill_chain?.summary) {
        setStaticAnalysis(oracle.sections.kill_chain.summary);
        setStaticRegimeGate(null);
        setVetoedOriginalAction(null);
        setStaticLoading(false);
        return;
      }

      const _kc = data.kill_chain ?? EMPTY_KC;
      const _spot = data.current_state?.spy_price ?? 0;
      const snapshotContext = {
        score:           _kc.score,
        verdict:         _kc.verdict,
        direction:       _kc.direction,
        confluence:      _kc.confluence,
        triggered_count: _kc.triggered_count,
        armed:           _kc.armed,
        bullish_points:  _kc.bullish_points,
        bearish_points:  _kc.bearish_points,
        spy_spot:        _spot,
        total_checks:    data.total_checks,
        activations:     data.activations,
        layers:          [
          { name: _kc.layer_1.name, triggered: _kc.layer_1.triggered, value: _kc.layer_1.value, unit: _kc.layer_1.unit, signal: _kc.layer_1.signal },
          { name: _kc.layer_2.name, triggered: _kc.layer_2.triggered, value: _kc.layer_2.value, unit: _kc.layer_2.unit, signal: _kc.layer_2.signal },
          { name: _kc.layer_3.name, triggered: _kc.layer_3.triggered, value: _kc.layer_3.value, unit: _kc.layer_3.unit, signal: _kc.layer_3.signal },
        ],
      };

      // PATH 2: Backend analyze endpoint
      try {
        const body = {
          title: "Kill Chain Macro Setup",
          action: "Analyze Confluence",
          kill_chain_snapshot: snapshotContext
        };
        const res = await fetch(KC_ANALYZE_URL, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        if (res.ok) {
          const json = await res.json();
          if (json.analysis) {
            setStaticAnalysis(json.analysis);
            setStaticRegimeGate(json.regime_gate ?? null);
            setVetoedOriginalAction(json.vetoed_original_action ?? null);
            setStaticLoading(false);
            return;
          }
        }
        throw new Error(`oracle/analyze returned ${res.status}`);
      } catch {
        setStaticAnalysis('Oracle analysis unavailable. Backend endpoint unreachable.');
        setStaticLoading(false);
      }
    };
    run();
  }, [data, oracle.loading, oracle.risk_level, oracle.sections.kill_chain?.summary]);

  const fetchData = useCallback(async () => {
    try {
      const [monitorRes, scanRes] = await Promise.all([
        killchainApi.monitor() as Promise<MonitorResponse>,
        killchainApi.scan() as Promise<any>,
      ]);
      setData(monitorRes);
      setScanParity({
        alert_level: scanRes?.alert_level,
        layers_active: scanRes?.layers_active,
        layers_total: scanRes?.layers_total,
        core_3layer: scanRes?.core_3layer,
      });
      setError(null);
      setLastRefresh(new Date());
    } catch (err: any) {
      setError(err.message ?? 'Kill chain fetch failed');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchData();
    const id = setInterval(fetchData, 60_000);
    return () => clearInterval(id);
  }, [fetchData]);

  if (loading && !data) return <LoadingScreen />;
  if (error && !data)   return <ErrorScreen message={error} onRetry={fetchData} />;
  if (!data)            return null;

  const kc = data.kill_chain ?? EMPTY_KC;
  const spotPrice = data.current_state?.spy_price ?? 0;

  const buildContext = (layerBrief: AiBriefingItem): AiBriefingItem => ({
    ...layerBrief,
    killChainContext: {
      score:           kc.score,
      verdict:         kc.verdict,
      direction:       kc.direction,
      confluence:      kc.confluence,
      triggered_count: kc.triggered_count,
      armed:           kc.armed,
      bullish_points:  kc.bullish_points,
      bearish_points:  kc.bearish_points,
      spy_spot:        spotPrice,
      total_checks:    data.total_checks,
      activations:     data.activations,
      layers: [
        { name: kc.layer_1.name, triggered: kc.layer_1.triggered, value: kc.layer_1.value, unit: kc.layer_1.unit, signal: kc.layer_1.signal },
        { name: kc.layer_2.name, triggered: kc.layer_2.triggered, value: kc.layer_2.value, unit: kc.layer_2.unit, signal: kc.layer_2.signal },
        { name: kc.layer_3.name, triggered: kc.layer_3.triggered, value: kc.layer_3.value, unit: kc.layer_3.unit, signal: kc.layer_3.signal },
      ],
    },
  });

  return (
    <div className="space-y-8">
      <KillChainHeader
        kc={kc}
        totalChecks={data.total_checks}
        activations={data.activations}
        lastRefresh={lastRefresh}
        onRefresh={fetchData}
        parity={scanParity}
      />

      <div className="grid grid-cols-12 gap-8">
        
        <div className="col-span-8 space-y-8">
          <div className="grid grid-cols-3 gap-6">
            {LAYERS.map(({ title, key }) => (
              <ConfluenceCard
                key={key}
                title={title}
                layer={kc[key]}
                onClick={(item) => setBrief(buildContext(item))}
              />
            ))}
          </div>

          <PnlWidget position={kc.position} spotPrice={spotPrice} onDrillDown={(item) => setBrief(buildContext(item))} />
          <SignalLog history={data.history ?? []} totalChecks={data.total_checks} onRowClick={(item) => setBrief(buildContext(item))} />
          <CpiBanner onDrillDown={(item) => setBrief(buildContext(item))} />
        </div>

        <div className="col-span-4 flex flex-col h-full bg-[#111113] rounded-2xl border border-white/5 shadow-[inset_0_1px_0_rgba(255,255,255,0.05)] overflow-hidden">
          <div className="px-5 py-4 border-b border-white/5 flex items-center justify-between bg-black/40">
            <div className="flex items-center gap-2">
              <Bot className="w-4 h-4 text-emerald-500" />
              <span className="text-xs font-black text-white uppercase tracking-widest">
                NYX ORACLE · KILL CHAIN
              </span>
            </div>
            {staticLoading && (
              <div className="w-3 h-3 border-2 border-emerald-500/20 border-t-emerald-500 rounded-full animate-spin" />
            )}
          </div>
          <div className="p-6 flex-1 overflow-y-auto" style={{ scrollbarWidth: 'none' }}>
            {staticLoading && !staticAnalysis ? (
              <div className="h-full flex flex-col items-center justify-center gap-4 text-zinc-500">
                <span className="text-[10px] uppercase tracking-widest font-black">Synthesizing Macro Setup...</span>
              </div>
            ) : staticAnalysis ? (
              <div className="space-y-4">
                <RegimeGateBadge
                  regimeGate={staticRegimeGate}
                  vetoedOriginalAction={vetoedOriginalAction}
                />
                <div className="text-[13px] text-zinc-300 leading-[1.7] font-medium whitespace-pre-wrap font-sans">
                  {staticAnalysis}
                </div>
              </div>
            ) : (
              <div className="h-full flex flex-col justify-center text-center gap-2 text-zinc-500">
                <span className="text-[10px] uppercase font-black tracking-widest">Oracle Offline</span>
                <span className="text-xs">No analysis available for current sequence.</span>
              </div>
            )}
          </div>
        </div>

      </div>

      <AnimatePresence>
        {brief && (
          <>
            <motion.div
              initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
              onClick={() => setBrief(null)}
              className="fixed inset-0 bg-black/70 backdrop-blur-sm z-[250]"
            />
            <AiBriefingPanel item={brief} onClose={() => setBrief(null)} />
          </>
        )}
      </AnimatePresence>
    </div>
  );
}

function LoadingScreen() {
  return (
    <div className="min-h-[300px] bg-[#050506] flex items-center justify-center rounded-2xl border border-white/5">
      <div className="flex flex-col items-center gap-6">
        <div className="relative w-12 h-12">
          <div className="absolute inset-0 border-2 border-emerald-500/10 rounded-full" />
          <div className="absolute inset-0 border-2 border-emerald-500 border-t-transparent rounded-full animate-spin" />
        </div>
        <span className="text-[10px] text-zinc-600 font-black uppercase tracking-[0.5em]">
          Synchronizing Confluence Grid
        </span>
      </div>
    </div>
  );
}

function ErrorScreen({ message, onRetry }: { message: string | null; onRetry: () => void }) {
  return (
    <div className="bg-rose-950/20 border border-rose-500/30 rounded-2xl p-6 flex items-center justify-between">
      <div className="flex items-center gap-3">
        <AlertTriangle className="w-5 h-5 text-rose-500" />
        <span className="text-xs font-bold text-rose-400 font-mono uppercase">Signal Lost: {message}</span>
      </div>
      <button
        onClick={onRetry}
        className="px-4 py-2 bg-rose-500/10 border border-rose-500/30 rounded-lg text-[10px] font-black text-rose-400 uppercase tracking-widest hover:bg-rose-500/20 transition-all"
      >
        Retry
      </button>
    </div>
  );
}
