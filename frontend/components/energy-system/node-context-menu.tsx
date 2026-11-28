"use client";

import {
  Ban,
  BookTemplate,
  Cable,
  Link2,
  Pencil,
  Power,
  Trash2,
} from "lucide-react";
import {
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  Text,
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
      <DropdownMenuItem onSelect={onEdit}>
        <Pencil size={13} className="opacity-60" />
        <Text as="span" size="sm">Edit properties</Text>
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
              <div className="flex items-center gap-2">
                <Link2 size={13} className="opacity-60" />
                <Text as="span" size="sm" truncate>{node.label}</Text>
              </div>
              <Text as="span" size="sm" mono tone="muted" className="shrink-0">
                {node.distance}
              </Text>
            </DropdownMenuItem>
          ))}
        </>
      )}

      {showConnectNearby && nearbyNodes.length === 0 && onConnectNearby && (
        <DropdownMenuItem onSelect={onConnectNearby}>
          <Cable size={13} className="opacity-60" />
          <Text as="span" size="sm">Connect to nearest</Text>
        </DropdownMenuItem>
      )}

      {showToggle && (
        <DropdownMenuItem onSelect={onToggle}>
          {enabled ? (
            <Ban size={13} className="opacity-60" />
          ) : (
            <Power size={13} className="opacity-60" />
          )}
          <Text as="span" size="sm">{enabled ? "Disable node" : "Enable node"}</Text>
        </DropdownMenuItem>
      )}

      {onSaveAsTemplate && (
        <DropdownMenuItem onSelect={onSaveAsTemplate}>
          <BookTemplate size={13} className="opacity-60" />
          <Text as="span" size="sm">Save as template</Text>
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
            <div className="flex items-center gap-2">
              <Trash2 size={13} />
              <Text as="span" size="sm">Delete</Text>
            </div>
            <DropdownMenuShortcut>Del</DropdownMenuShortcut>
          </DropdownMenuItem>
        </>
      )}
    </FloatingMenu>
  );
}
