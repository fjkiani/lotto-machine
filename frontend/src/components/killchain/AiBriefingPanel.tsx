import React, { useState, useEffect } from 'react';
import { motion } from 'framer-motion';
import { X, Crosshair, ShieldAlert, MessageSquareCode, Zap } from 'lucide-react';
import type { AiBriefingItem } from './types';
import { useOracle } from '../../hooks/useOracle';
import { API_URL } from '../../lib/api';
import { RegimeGateBadge, type RegimeGate } from '../signals/RegimeGateBadge';

interface Props {
  item: AiBriefingItem;
  onClose: () => void;
}

const KC_ANALYZE_URL = `${API_URL}/oracle/analyze`;

type OracleMode = 'unified' | 'kc-snapshot' | 'error';

export const AiBriefingPanel: React.FC<Props> = ({ item, onClose }) => {
  const [analysis, setAnalysis]     = useState<string | null>(null);
  const [loading, setLoading]       = useState(true);
  const [oracleMode, setOracleMode] = useState<OracleMode>('unified');
  const [regimeGate, setRegimeGate] = useState<RegimeGate | null>(null);
  const [vetoedOriginalAction, setVetoedOriginalAction] = useState<string | null>(null);

  const oracle = useOracle();

  useEffect(() => {
    if (oracle.loading) return;

    setLoading(true);
    setAnalysis(null);
    setRegimeGate(null);
    setVetoedOriginalAction(null);

    const run = async () => {
      // PATH 1: Unified oracle sections (primary)
      if (oracle.risk_level !== 'UNKNOWN' && oracle.sections.kill_chain?.summary) {
        setAnalysis(oracle.sections.kill_chain.summary);
        setOracleMode('unified');
        setLoading(false);
        return;
      }

      // PATH 2: KC snapshot → backend oracle/analyze
      try {
        const body: Record<string, any> = {
          title:   item.title,
          action:  item.action,
          value:   String(item.value ?? item.price ?? ''),
          unit:    item.unit,
          result:  item.result,
          goal:    item.goal,
          meaning: item.meaning,
          status:  item.status,
          slug:    item.slug,
        };
        if (item.killChainContext) body.kill_chain_snapshot = item.killChainContext;

        const res = await fetch(KC_ANALYZE_URL, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        if (res.ok) {
          const json = await res.json();
          if (json.analysis) {
            setAnalysis(json.analysis);
            setRegimeGate(json.regime_gate ?? null);
            setVetoedOriginalAction(json.vetoed_original_action ?? null);
            setOracleMode(json.error ? 'error' : 'kc-snapshot');
            setLoading(false);
            return;
          }
        }
        throw new Error(`oracle/analyze returned ${res.status}`);

      } catch {
        setAnalysis('Oracle analysis unavailable. Backend endpoint unreachable.');
        setOracleMode('error');
        setLoading(false);
      }
    };

    run();
  }, [item, oracle.loading, oracle.risk_level, oracle.sections.kill_chain?.summary]);

  const modeBadge: Record<OracleMode, { label: string; color: string }> = {
    unified:       { label: 'UNIFIED · NYX', color: 'text-cyan-400' },
    'kc-snapshot': { label: 'KC · BACKEND',  color: 'text-orange-400' },
    error:         { label: 'OFFLINE',       color: 'text-rose-500' },
  };
  const badge = modeBadge[oracleMode];

  return (
    <motion.div
      initial={{ x: '100%' }}
      animate={{ x: 0 }}
      exit={{ x: '100%' }}
      transition={{ type: 'spring', damping: 30, stiffness: 300 }}
      className="fixed top-0 right-0 h-full w-[480px] bg-[#0c0c0e] border-l border-white/10 z-[300] shadow-[-20px_0_60px_rgba(0,0,0,0.6)] flex flex-col"
    >
      {/* Header */}
      <div className="p-6 border-b border-white/5 flex items-center justify-between bg-black/40 backdrop-blur-xl">
        <div className="flex items-center gap-3">
          <Crosshair className="w-5 h-5 text-emerald-500" />
          <div>
            <span className="block text-[10px] font-black text-zinc-400 uppercase tracking-widest">
              Execution Oracle
            </span>
            <span className="block text-sm font-black text-white uppercase tracking-tighter">
              ZETA_STRATEGY_NODE · <span className={`text-xs ${badge.color}`}>{badge.label}</span>
            </span>
          </div>
        </div>
        <button
          onClick={onClose}
          className="p-2 hover:bg-zinc-900 rounded-full text-zinc-500 hover:text-white transition-colors"
        >
          <X className="w-5 h-5" />
        </button>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-y-auto p-8 space-y-8" style={{ scrollbarWidth: 'none' }}>
        {loading ? (
          <div className="h-full flex flex-col items-center justify-center gap-6">
            <div className="relative w-16 h-16">
              <div className="absolute inset-0 border-2 border-emerald-500/10 rounded-full" />
              <div className="absolute inset-0 border-2 border-emerald-500 border-t-transparent rounded-full animate-spin" />
            </div>
            <div className="text-center space-y-1">
              <span className="block text-[10px] font-black font-mono text-emerald-400 uppercase tracking-[0.6em] animate-pulse">
                Running Confluence Scan
              </span>
              <span className="block text-[10px] font-mono text-zinc-600 uppercase tracking-widest">
                Backend Oracle Analysis
              </span>
            </div>
          </div>
        ) : (
          <>
            {/* Signal card */}
            <section className="space-y-4">
              <div className="flex items-center gap-3">
                <ShieldAlert className="w-4 h-4 text-emerald-500" />
                <span className="text-xs font-black text-white uppercase tracking-widest">Strategy Logic</span>
              </div>
              <div className="bg-zinc-950 p-5 rounded-2xl border border-white/5 space-y-4 shadow-inner">
                <div className="flex justify-between items-start">
                  <div>
                    <span className="block text-[10px] font-black text-zinc-400 uppercase tracking-widest mb-1">
                      Signal Node
                    </span>
                    <span className="block text-sm font-black text-white">{item.title ?? item.action}</span>
                  </div>
                  <div
                    className={`px-2 py-0.5 rounded text-[9px] font-black uppercase ${
                      item.status === 'pass'
                        ? 'bg-emerald-500/10 text-emerald-500'
                        : 'bg-rose-500/10 text-rose-500'
                    }`}
                  >
                    {item.status ?? 'Active'}
                  </div>
                </div>
                <div className="flex justify-between items-end">
                  <span className="text-3xl font-black text-white font-mono tracking-tighter">
                    {item.value ?? item.price}
                  </span>
                  <span className="text-[10px] font-mono text-zinc-400 uppercase tracking-widest">
                    SLUG: {item.slug ?? 'n/a'}
                  </span>
                </div>
              </div>
            </section>

            <RegimeGateBadge regimeGate={regimeGate} vetoedOriginalAction={vetoedOriginalAction} />

            {/* Oracle text */}
            <section className="space-y-4">
              <div className="flex items-center gap-3">
                <MessageSquareCode className="w-4 h-4 text-purple-500" />
                <span className="text-xs font-black text-white uppercase tracking-widest">Oracle Analysis</span>
                <span className={`ml-auto flex items-center gap-1 text-[9px] font-bold uppercase tracking-widest ${badge.color}`}>
                  <Zap className="w-3 h-3" /> {badge.label}
                </span>
              </div>
              <div className="text-sm text-zinc-300 leading-relaxed font-medium whitespace-pre-wrap font-sans bg-zinc-950/30 p-5 rounded-xl border border-white/[0.02]">
                {analysis}
              </div>
            </section>
          </>
        )}
      </div>
    </motion.div>
  );
};
