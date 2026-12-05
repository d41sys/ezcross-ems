"use client";

import {
  CommunityEnvIcon,
  DispatchWaveIcon,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  EditWorkbenchIcon,
  NetworkViewIcon,
  PlugWorkbenchIcon,
  PowerWorkbenchIcon,
  TemplatesWorkbenchIcon,
  Text,
  TrashWorkbenchIcon,
} from "@/components/ui";
import { FloatingMenu } from "./floating-menu";

export interface NearbyNode {
  id: string;
  label: string;
  distance: string;
}

interface NodeContextMenuProps {
  x: number;
  y: number;
  label: string;
  canDelete?: boolean;
  enabled?: boolean;
  showConnectNearby?: boolean;
  showToggle?: boolean;
  nearbyNodes?: NearbyNode[];
  onEdit: () => void;
  onToggle: () => void;
  onDelete: () => void;
  onConnectNearby?: () => void;
  onConnectTo?: (nodeId: string) => void;
  onSaveAsTemplate?: () => void;
  onOpenRuns?: () => void;
  communities?: Array<{ id: number; name: string }>;
  onAddToCommunity?: (id: number) => void;
  onClose: () => void;
}

export function NodeContextMenu({
  x,
  y,
  label,
  canDelete = true,
  enabled = true,
  showConnectNearby = false,
  showToggle = true,
  nearbyNodes = [],
  onEdit,
  onToggle,
  onDelete,
  onConnectNearby,
  onConnectTo,
  onSaveAsTemplate,
  onOpenRuns,
  communities = [],
  onAddToCommunity,
  onClose,
}: NodeContextMenuProps) {
  return (
    <FloatingMenu
      x={x}
      y={y}
      title={label}
      onClose={onClose}
      ariaLabel={`${label} actions`}
    >
      {onOpenRuns && (
        <DropdownMenuItem onSelect={onOpenRuns}>
          <DispatchWaveIcon aria-hidden="true" />
          Open experiments
        </DropdownMenuItem>
      )}
      <DropdownMenuItem onSelect={onEdit}>
        <EditWorkbenchIcon aria-hidden="true" />
        Edit properties
      </DropdownMenuItem>

      {showConnectNearby && nearbyNodes.length > 0 && onConnectTo && (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuLabel>Connect to…</DropdownMenuLabel>
          {nearbyNodes.map((node) => (
            <DropdownMenuItem
              key={node.id}
              onSelect={() => onConnectTo(node.id)}
              className="justify-between"
            >
              <span className="flex min-w-0 items-center gap-2">
                <NetworkViewIcon aria-hidden="true" />
                <span className="truncate">{node.label}</span>
              </span>
              <Text as="span" size="xs" mono tone="muted" className="shrink-0">
                {node.distance}
              </Text>
            </DropdownMenuItem>
          ))}
        </>
      )}

      {showConnectNearby && nearbyNodes.length === 0 && onConnectNearby && (
        <DropdownMenuItem onSelect={onConnectNearby}>
          <PlugWorkbenchIcon aria-hidden="true" />
          Connect to nearest
        </DropdownMenuItem>
      )}

      {showToggle && (
        <DropdownMenuItem onSelect={onToggle}>
          <PowerWorkbenchIcon aria-hidden="true" />
          {enabled ? "Disable node" : "Enable node"}
        </DropdownMenuItem>
      )}

      {onAddToCommunity && (
        <DropdownMenuSub>
          <DropdownMenuSubTrigger>
            <CommunityEnvIcon aria-hidden="true" />
            Add to community
          </DropdownMenuSubTrigger>
          <DropdownMenuSubContent>
            {communities.length === 0 ? (
              <DropdownMenuItem disabled>No available communities</DropdownMenuItem>
            ) : communities.map((community) => (
              <DropdownMenuItem key={community.id} onSelect={() => onAddToCommunity(community.id)}>
                {community.name}
              </DropdownMenuItem>
            ))}
          </DropdownMenuSubContent>
        </DropdownMenuSub>
      )}

      {onSaveAsTemplate && (
        <DropdownMenuItem onSelect={onSaveAsTemplate}>
          <TemplatesWorkbenchIcon aria-hidden="true" />
          Save as template
        </DropdownMenuItem>
      )}

      {canDelete && (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            danger
            onSelect={onDelete}
            className="justify-between"
          >
            <span className="flex items-center gap-2">
              <TrashWorkbenchIcon aria-hidden="true" />
              Delete
            </span>
            <DropdownMenuShortcut>Del</DropdownMenuShortcut>
          </DropdownMenuItem>
        </>
      )}
    </FloatingMenu>
  );
}
