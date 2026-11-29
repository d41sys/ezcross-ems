// digires-ds-escape: React Flow node/edge colours are runtime style values (resolved from DS tokens).
"use client";

import { useEffect, useMemo } from "react";
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  type Node,
  type Edge,
  useNodesState,
  useEdgesState,
  MarkerType,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Button, ChartCard, Text } from '@/components/ui';
interface LecNode {
  lec_id: string;
  name: string;
  total_generation_kw: number;
  total_consumption_kw: number;
  net_position_kw: number; // positive = exporter, negative = importer
}

interface P2PTransaction {
  from_lec_id: string;
  to_lec_id: string;
  energy_kwh: number;
  price_per_kwh: number;
  total_price: number;
}

interface P2PTransactionGraphProps {
  lecs: LecNode[];
  transactions: P2PTransaction[];
  onLecClick?: (lec_id: string) => void;
}

// Color coding legend entries (DS status tokens)
const LEGEND_ENTRIES = [
  { color: "var(--success-solid)", label: "Strong exporter" },
  { color: "var(--status-green)", label: "Weak exporter" },
  { color: "var(--status-gray)", label: "Balanced" },
  { color: "var(--warning-solid)", label: "Weak importer" },
  { color: "var(--danger-solid)", label: "Strong importer" },
] as const;

// Color coding based on net position
function getLecColor(netPosition: number): string {
  if (netPosition > 10) return LEGEND_ENTRIES[0].color; // Strong exporter
  if (netPosition > 0) return LEGEND_ENTRIES[1].color; // Weak exporter
  if (netPosition === 0) return LEGEND_ENTRIES[2].color; // Balanced
  if (netPosition > -10) return LEGEND_ENTRIES[3].color; // Weak importer
  return LEGEND_ENTRIES[4].color; // Strong importer
}

// Edge width based on energy amount
function getEdgeWidth(energy: number, maxEnergy: number): number {
  const minWidth = 1;
  const maxWidth = 6;
  if (maxEnergy === 0) return minWidth;
  return minWidth + (energy / maxEnergy) * (maxWidth - minWidth);
}

export function P2PTransactionGraph({
  lecs,
  transactions,
  onLecClick,
}: P2PTransactionGraphProps) {
  // Convert LECs to React Flow nodes
  const initialNodes: Node[] = useMemo(() => {
    // Simple circular layout
    const radius = 200;
    const centerX = 300;
    const centerY = 250;

    return lecs.map((lec, index) => {
      const angle = (2 * Math.PI * index) / lecs.length;
      const x = centerX + radius * Math.cos(angle) - 75;
      const y = centerY + radius * Math.sin(angle) - 40;

      return {
        id: lec.lec_id,
        position: { x, y },
        data: {
          label: (
            <Button
              variant="bare"
              size="bare"
              className="flex flex-col items-center gap-2 rounded-lg p-2"
              aria-label={`${lec.name}: net position ${lec.net_position_kw > 0 ? '+' : ''}${lec.net_position_kw.toFixed(1)} kW ${lec.net_position_kw > 0 ? 'exporter' : 'importer'}. Click to view details.`}
              onClick={() => onLecClick?.(lec.lec_id)}
            >
              <div
                className="flex size-16 items-center justify-center rounded-full text-(--interactive-primary-text)"
                style={{ backgroundColor: getLecColor(lec.net_position_kw) }}
              >
                <Text as="span" size="sm" weight="semibold">{lec.name}</Text>
              </div>
              <Text as="span" size="sm" mono weight="medium">
                {lec.net_position_kw > 0 ? "+" : ""}
                {lec.net_position_kw.toFixed(1)} kW
              </Text>
              <Text as="span" size="xs" tone="soft">
                {lec.net_position_kw > 0 ? "Exporter" : "Importer"}
              </Text>
            </Button>
          ),
        },
        type: "default",
      };
    });
  }, [lecs, onLecClick]);

  // Convert transactions to React Flow edges
  const initialEdges: Edge[] = useMemo(() => {
    const maxEnergy = Math.max(...transactions.map((t) => t.energy_kwh), 1);

    return transactions.map((tx, index) => ({
      id: `edge-${index}`,
      source: tx.from_lec_id,
      target: tx.to_lec_id,
      type: "default",
      animated: true,
      style: {
        stroke: "var(--info-solid)",
        strokeWidth: getEdgeWidth(tx.energy_kwh, maxEnergy),
      },
      markerEnd: {
        type: MarkerType.ArrowClosed,
        color: "var(--info-solid)",
      },
      label: `${tx.energy_kwh.toFixed(1)} kWh`,
      labelStyle: {
        fill: "var(--text-default)",
        fontFamily: "var(--font-mono)",
        fontWeight: 500,
        fontSize: 11,
      },
      labelBgStyle: {
        fill: "var(--surface-default)",
        fillOpacity: 0.9,
      },
      labelBgPadding: [4, 2] as [number, number],
    }));
  }, [transactions]);

  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(initialEdges);

  // Update nodes when lecs change
  useEffect(() => {
    setNodes(initialNodes);
  }, [initialNodes, setNodes]);

  // Update edges when transactions change
  useEffect(() => {
    setEdges(initialEdges);
  }, [initialEdges, setEdges]);

  return (
    <ChartCard
      title="P2P energy transactions"
      description={`${lecs.length} communities · ${transactions.length} trades`}
      legend={LEGEND_ENTRIES.map((entry) => ({ label: entry.label, color: entry.color, shape: 'dot' as const }))}
      height={500}
    >
      <div
        className="h-full w-full"
        role="group"
        aria-label={`Peer-to-peer energy trading graph showing ${lecs.length} local energy communities and ${transactions.length} transactions. ${lecs.map((l) => `${l.name}: net ${l.net_position_kw > 0 ? 'exporter' : 'importer'}`).join('; ')}.`}
      >
        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          fitView
          attributionPosition="bottom-left"
        >
          <Background />
          <Controls />
          <MiniMap />
        </ReactFlow>
      </div>
    </ChartCard>
  );
}
