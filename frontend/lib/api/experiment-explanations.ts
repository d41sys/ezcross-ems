import { apiFetch } from '@/lib/api/core'
import type { ExplanationArtifact, ExplanationBlock } from '@/types/explanation-artifact'

export async function triggerExplanation(
  experimentId: number,
  token: string,
  force: boolean = false,
): Promise<{ artifact_id: number; status: string; version: number; error?: string }> {
  return apiFetch(`/api/v1/experiments/${experimentId}/explanations`, {
    token,
    method: 'POST',
    body: JSON.stringify({ force }),
  })
}

export async function listExplanations(
  experimentId: number,
  token: string,
): Promise<ExplanationArtifact[]> {
  return apiFetch(`/api/v1/experiments/${experimentId}/explanations`, { token })
}

export async function getExplanationArtifact(
  artifactId: number,
  token: string,
): Promise<ExplanationArtifact> {
  return apiFetch(`/api/v1/explanation-artifacts/${artifactId}`, { token })
}

export async function getExplanationBlock(
  artifactId: number,
  blockId: string,
  token: string,
): Promise<ExplanationBlock> {
  return apiFetch(
    `/api/v1/explanation-artifacts/${artifactId}/blocks/${encodeURIComponent(blockId)}`,
    { token },
  )
}
