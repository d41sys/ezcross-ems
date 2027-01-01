import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, expectTypeOf, it } from 'vitest'

import type {
  ComparisonDispatch,
  ComparisonSummary,
} from '@/lib/api/comparisons'
import type {
  Dataset,
  DatasetCategory,
  DatasetPreview,
  FileType,
} from '@/lib/api/datasets'
import type {
  Environment,
  EnvironmentFileUploadResponse as FrontendEnvironmentFileUploadResponse,
  EnvironmentRun,
  EnvironmentRunCreate as FrontendEnvironmentRunCreate,
  Simulation,
} from '@/lib/api/environments'
import {
  OPENAPI_CONTRACT_SHA256,
  type AlgorithmComparisonDispatchResponse,
  type AlgorithmComparisonResponse,
  type ApiPaths,
  type DatasetCategory as ContractDatasetCategory,
  type DatasetPreviewResponse,
  type DatasetResponse,
  type EnvironmentDetailResponse,
  type EnvironmentFileUploadResponse,
  type EnvironmentListItem,
  type EnvironmentResponse,
  type EnvironmentRunCreate as ContractEnvironmentRunCreate,
  type EnvironmentRunResponse,
  type ExperimentOut,
  type ExperimentSummaryOut,
  type FileType as ContractFileType,
  type ForecastTaskResponse,
  type SimulationDetail,
  type SimulationResponse,
  type SimulationStatus,
  type WorkspaceCreate as ContractWorkspaceCreate,
  type WorkspaceInviteRead,
  type WorkspaceMemberRead,
  type WorkspaceRead,
} from '@/lib/api/generated/contract'
import type {
  Workspace,
  WorkspaceCreate as FrontendWorkspaceCreate,
  WorkspaceInvite,
  WorkspaceMember,
} from '@/lib/api/workspaces'

const SPEC_PATH = resolve(process.cwd(), '../spec/openapi-core.json')

describe('Application API OpenAPI contract', () => {
  it('matches the SHA-256 digest of spec/openapi-core.json', () => {
    const rawSpec = readFileSync(SPEC_PATH, 'utf8')
    const actualSha256 = createHash('sha256').update(rawSpec, 'utf8').digest('hex')

    expect(OPENAPI_CONTRACT_SHA256).toBe(actualSha256)
  })

  it('covers workspaces, environments, datasets, runs, and results paths', () => {
    const spec = JSON.parse(readFileSync(SPEC_PATH, 'utf8')) as {
      openapi: string
      paths: Record<string, unknown>
      components: { schemas: Record<string, unknown> }
    }

    expect(spec.openapi).toMatch(/^3\.1\./)
    expect(spec.paths).toHaveProperty('/api/v1/workspaces')
    expect(spec.paths).toHaveProperty('/api/v1/environments')
    expect(spec.paths).toHaveProperty('/api/v1/datasets')
    expect(spec.paths).toHaveProperty('/api/v1/environments/{environment_id}/runs')
    expect(spec.paths).toHaveProperty('/api/v1/experiments')
    expect(spec.paths).toHaveProperty('/api/v1/experiments/{experiment_id}/results')
    expect(spec.paths).toHaveProperty('/api/v1/simulations/{simulation_id}')
    expect(spec.paths).toHaveProperty('/api/v1/simulations/{simulation_id}/detail')
    expect(spec.paths).toHaveProperty('/api/v1/comparisons/{comparison_id}')
    expect(spec.paths).toHaveProperty('/api/v1/comparisons/{comparison_id}/dispatch')
    expect(Object.keys(spec.components.schemas).length).toBeGreaterThan(0)
  })

  it('enforces compile-time structural compatibility for workspaces DTOs', () => {
    type WorkspaceSharedKeys =
      | 'id'
      | 'name'
      | 'slug'
      | 'description'
      | 'owner_id'
      | 'created_at'
      | 'updated_at'

    expectTypeOf<Pick<WorkspaceRead, WorkspaceSharedKeys>>().toEqualTypeOf<
      Pick<Workspace, WorkspaceSharedKeys>
    >()
    expectTypeOf<WorkspaceInviteRead>().toEqualTypeOf<WorkspaceInvite>()
    expectTypeOf<WorkspaceMemberRead>().toExtend<WorkspaceMember>()
    expectTypeOf<FrontendWorkspaceCreate>().toExtend<ContractWorkspaceCreate>()
    expectTypeOf<
      ApiPaths['/api/v1/workspaces']['get']['responses'][200]
    >().toEqualTypeOf<WorkspaceRead[]>()
    expectTypeOf<
      ApiPaths['/api/v1/workspaces']['post']['requestBody']
    >().toEqualTypeOf<ContractWorkspaceCreate>()
  })

  it('enforces compile-time structural compatibility for environments DTOs', () => {
    type EnvironmentSharedKeys =
      | 'id'
      | 'name'
      | 'description'
      | 'country'
      | 'latitude'
      | 'longitude'
      | 'created_at'
      | 'updated_at'

    expectTypeOf<
      Pick<EnvironmentResponse, EnvironmentSharedKeys>
    >().toEqualTypeOf<Pick<Environment, EnvironmentSharedKeys>>()
    expectTypeOf<EnvironmentFileUploadResponse>().toExtend<FrontendEnvironmentFileUploadResponse>()
    expectTypeOf<
      ApiPaths['/api/v1/environments']['get']['responses'][200]
    >().toEqualTypeOf<EnvironmentListItem[]>()
    expectTypeOf<
      ApiPaths['/api/v1/environments/{environment_id}']['get']['responses'][200]
    >().toEqualTypeOf<EnvironmentDetailResponse>()
  })

  it('enforces compile-time structural compatibility for datasets DTOs', () => {
    type DatasetSharedKeys =
      | 'id'
      | 'name'
      | 'description'
      | 'file_type'
      | 'category'
      | 'file_size_bytes'
      | 'row_count'
      | 'tags'
      | 'uploaded_by'
      | 'created_at'
      | 'updated_at'

    expectTypeOf<ContractDatasetCategory>().toEqualTypeOf<DatasetCategory>()
    expectTypeOf<ContractFileType>().toEqualTypeOf<FileType>()
    expectTypeOf<DatasetPreviewResponse>().toEqualTypeOf<DatasetPreview>()
    expectTypeOf<Pick<DatasetResponse, DatasetSharedKeys>>().toEqualTypeOf<
      Pick<Dataset, DatasetSharedKeys>
    >()
    expectTypeOf<
      ApiPaths['/api/v1/datasets']['get']['responses'][200]
    >().toEqualTypeOf<DatasetResponse[]>()
    expectTypeOf<
      ApiPaths['/api/v1/datasets/{dataset_id}/preview']['get']['responses'][200]
    >().toEqualTypeOf<DatasetPreviewResponse>()
  })

  it('enforces compile-time structural compatibility for runs DTOs', () => {
    type RunSharedKeys =
      | 'id'
      | 'environment_id'
      | 'algorithm'
      | 'selected_simulation_ids'
      | 'input_metadata_snapshot'
      | 'error_message'
      | 'started_at'
      | 'completed_at'
      | 'created_at'
      | 'updated_at'

    expectTypeOf<FrontendEnvironmentRunCreate>().toExtend<ContractEnvironmentRunCreate>()
    expectTypeOf<Pick<EnvironmentRunResponse, RunSharedKeys>>().toEqualTypeOf<
      Pick<EnvironmentRun, RunSharedKeys>
    >()
    expectTypeOf<SimulationStatus>().toEqualTypeOf<Simulation['status']>()
    expectTypeOf<
      ApiPaths['/api/v1/environments/{environment_id}/runs']['get']['responses'][200]
    >().toEqualTypeOf<EnvironmentRunResponse[]>()
    expectTypeOf<
      ApiPaths['/api/v1/simulations/{simulation_id}']['get']['responses'][200]
    >().toEqualTypeOf<SimulationResponse>()
    expectTypeOf<
      ApiPaths['/api/v1/experiments']['get']['responses'][200]
    >().toEqualTypeOf<ExperimentSummaryOut[]>()
    expectTypeOf<
      ApiPaths['/api/v1/experiments/{experiment_id}']['get']['responses'][200]
    >().toEqualTypeOf<ExperimentOut>()
    expectTypeOf<
      ApiPaths['/api/v1/forecast-tasks']['get']['responses'][200]
    >().toEqualTypeOf<ForecastTaskResponse[]>()
  })

  it('enforces compile-time structural compatibility for results DTOs', () => {
    type ComparisonSharedKeys =
      | 'id'
      | 'building_id'
      | 'year'
      | 'pv_factor'
      | 'bat_capacity_kwh'
      | 'bat_power_kw'
      | 'soc_min'
      | 'soc_max'
      | 'soc_initial'
      | 'charge_efficiency'
      | 'discharge_efficiency'
      | 'power_contract_kw'
      | 'status'
      | 'task_id'
      | 'error_message'
      | 'mpc_horizon_hours'
      | 'mpc_step_hours'
      | 'created_at'
      | 'completed_at'
      | 'solve_time_s'

    expectTypeOf<AlgorithmComparisonDispatchResponse>().toEqualTypeOf<ComparisonDispatch>()
    expectTypeOf<
      Pick<AlgorithmComparisonResponse, ComparisonSharedKeys>
    >().toEqualTypeOf<Pick<ComparisonSummary, ComparisonSharedKeys>>()
    expectTypeOf<
      ApiPaths['/api/v1/simulations/{simulation_id}/detail']['get']['responses'][200]
    >().toEqualTypeOf<SimulationDetail>()
    expectTypeOf<
      ApiPaths['/api/v1/comparisons/{comparison_id}']['get']['responses'][200]
    >().toEqualTypeOf<AlgorithmComparisonResponse>()
    expectTypeOf<
      ApiPaths['/api/v1/comparisons/{comparison_id}/dispatch']['get']['responses'][200]
    >().toEqualTypeOf<AlgorithmComparisonDispatchResponse>()
    expectTypeOf<
      ApiPaths['/api/v1/experiments/{experiment_id}/results']['get']['responses'][200]
    >().toEqualTypeOf<Record<string, unknown>>()
  })
})
