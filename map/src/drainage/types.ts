import type { GeometryDocument } from '../layers/types'

export type SchemeId = 'centralized' | 'distributed' | 'centralized_lid' | 'distributed_lid' | 'uploaded'
export type DrainageModelId = 'gz-drainage-synthetic-v1' | 'selected-area-drainage-v2' | 'uploaded-network-drainage-v3' | 'uploaded-network-comparison-v4' | 'uploaded-network-planning-v5' | 'uploaded-network-assessment-v6'
export interface DrainageAssessmentOptions {
  annual_event_count: number; infiltration_value_cny_m3: number; carbon_value_cny_tonne: number
  pipe_material_kgco2e_equiv_m: number; pipe_maintenance_kgco2e_equiv_m_year: number
  outfall_material_kgco2e_each: number; outfall_maintenance_kgco2e_each_year: number
  lid_material_kgco2e_m2: number; lid_maintenance_kgco2e_m2_year: number
  transport_construction_fraction: number; end_of_life_fraction: number; sensitivity_fraction: number; factor_source: string
}
export interface DrainagePayback { status: 'recovered' | 'not_recovered_within_horizon' | 'no_additional_investment'; years: number | null }
export interface DrainageSchemeAssessment {
  carbon: { total_kgco2e: number; stages_kgco2e: Record<string, number>; method: string;
    inventory: { id: string; name: string; quantity: number; unit: string; factor: number; annual_factor: number; material_kgco2e: number; annual_maintenance_kgco2e: number }[] }
  internal_lcc_cny: number; external_carbon_npv_cny: number; gross_lifecycle_cost_cny: number; net_lifecycle_cost_cny: number
  benefit: { event_reduced_network_inflow_m3: number; event_credited_infiltration_m3: number; annual_credited_volume_m3: number;
    annual_cny: number; npv_cny: number; excluded_lid_end_storage_m3: number; basis: string }
}
export interface DrainageAssessment {
  horizon_years: number; discount_rate: number; options: DrainageAssessmentOptions
  functional_unit: { area_m2: number; years: number; scope: string }
  annualization: string; service_life_assumption: string; payback_method: string; sensitivity_method: string; exclusions: string[]
  reference: { doi: string; verified_scope: string; concepts: string[]; not_reproduced: string[] }
  ranking: SchemeId[]
  comparisons: { id: string; name: string; reference_scheme_id: SchemeId; scheme_id: SchemeId; incremental_initial_cny: number;
    incremental_annual_cost_cny: number; annual_benefit_cny: number; incremental_terminal_cny: number;
    incremental_npv_cny: number; payback: DrainagePayback;
    cashflow: { year: number; cumulative_npv_cny: number }[];
    sensitivity: { id: string; name: string; cost_multiplier: number; benefit_multiplier: number; npv_cny: number; payback: DrainagePayback }[] }[]
}
export interface DrainagePlanningOptions {
  distributed_outlet_count: number; design_rain_mm_h: number; design_runoff_coefficient: number
  capacity_safety_factor: number; assumed_slope: number; assumed_manning_n: number
  pipe_cost_300_cny_m: number; outfall_cost_cny: number; maintenance_fraction: number
  discount_rate: number; disposal_fraction: number; lid_coverage_fraction: number
  lid_storage_mm: number; lid_infiltration_mm_h: number; lid_unit_cost_cny_m2: number
}
export interface DrainageComparisonOptions {
  storage_depth_mm: number
  distributed_sites_per_component: number
  release_fraction: number
  centralized_unit_cost_cny_m3: number
  distributed_unit_cost_cny_m3: number
  centralized_fixed_cost_cny: number
  distributed_fixed_cost_cny: number
}
export interface DrainageAssetRef { asset_id: string; version: string }
export interface DrainageInput {
  model_id: DrainageModelId
  selection: GeometryDocument | null
  peak_rain_mm_h: number
  rain_duration_min: number
  runoff_coefficient: number
  analysis_years: number
  pipe_asset?: DrainageAssetRef | null
  node_asset?: DrainageAssetRef | null
  flow_direction?: 'source_order' | 'reverse_order'
  pipe_capacity_m3_s?: number
  package_id?: string | null
  comparison_options?: DrainageComparisonOptions
  planning_options?: DrainagePlanningOptions
  assessment_options?: DrainageAssessmentOptions
}
export interface Catchment {
  id: string
  name: string
  geometry: GeometryDocument
  area_m2: number
  center: number[]
  ponding_geometry?: GeometryDocument
}
export interface DrainagePipe {
  id: string
  name: string
  geometry: { type: 'LineString'; coordinates: number[][] }
  capacity_m3_s: number
  length_m: number
  unit_cost_cny_m: number
  catchment_ids?: string[]
  source_feature_id?: string | number
  start_node_id?: string
  end_node_id?: string
  subnetwork_id?: string
  is_proposed_connector?: boolean
  design_diameter_m?: number
  routing_weight_factor?: number
  corridor_basis?: string
  source_properties?: { road_names?: string[] }
}
export interface Outlet {
  id: string
  name: string
  coordinate: number[]
  catchment_ids: string[]
  capacity_m3_s: number
  subnetwork_id?: string
  map_label?: string
}
export interface SchemeGeometry {
  id: SchemeId
  name: string
  pipes: DrainagePipe[]
  outlets: Outlet[]
  topology?: 'centralized' | 'distributed'
  infrastructure?: 'GREI' | 'LID-GREI'
  facilities?: { id: string; node_id: string; coordinate: number[]; capacity_m3: number; release_capacity_m3_s: number; name: string; basis: string; role?: string }[]
}
export interface DrainageModel {
  id: DrainageModelId
  version: string
  name: string
  synthetic: boolean
  source: string
  anchor: number[]
  boundary: GeometryDocument
  catchments: Catchment[]
  buildings: { id: string; geometry: GeometryDocument; height_m: number }[]
  schemes: SchemeGeometry[]
  geometry_source?: 'uploaded'
  network?: { pipe_count: number; node_count: number; matched_manhole_count: number;
    direction: 'source_order' | 'reverse_order' | 'scenario_planned'; nodes: { id: string; coordinate: number[] }[];
    sources: { asset_id?: string; package_id?: string; version: string; name: string }[];
    package_id?: string; validation?: { warnings: string[] }; analysis_kind?: 'comparison' | 'planning'; component_count?: number;
    planning?: { reference_doi: string; actual_distributed_outlets: number; candidate_bridge_count: number; source_component_count: number;
      layout_basis?: string;
      options: DrainagePlanningOptions; root_selection: string; network_generation: string; sizing: string; lid: string };
    comparison?: { equal_storage_budget_m3: number; equal_release_budget_m3_s: number; placement_note: string } }
  assumptions: { step_seconds: number; depth_limit_m: number; method: string; cost_basis: string }
}
export interface DrainageFrame {
  elapsed_s: number
  rain_mm_h: number
  outflow_m3_s: number
  storage_m3: number
  excess_inflow_m3_s: number
  nodes: { outlet_id: string; catchment_ids: string[]; inflow_m3_s: number; outflow_m3_s: number;
    storage_m3: number; ponding_depth_m: number; over_capacity: boolean }[]
  pipes?: { pipe_id: string; outflow_m3_s: number; over_capacity: boolean }[]
  junctions?: { node_id: string; storage_m3: number; over_capacity: boolean }[]
  uncontrolled_storage_m3?: number
  facility_storage_m3?: number
  infiltration_m3?: number
  facilities?: { facility_id: string; storage_m3: number; capture_m3_s: number; release_m3_s: number; fill_fraction: number }[]
}
export interface DrainageMetrics {
  runoff_volume_m3: number
  outflow_volume_m3: number
  max_storage_m3: number
  end_storage_m3: number
  max_ponding_depth_m: number
  peak_outflow_m3_s: number
  over_capacity_minutes: number
  construction_cny: number
  maintenance_npv_cny: number
  lifecycle_cost_cny: number
  mass_balance_error_m3: number
  meets_demo_limit: boolean
  max_uncontrolled_storage_m3?: number
  max_facility_storage_m3?: number
  end_uncontrolled_storage_m3?: number
  facility_count?: number
  added_storage_capacity_m3?: number
  infiltrated_volume_m3?: number
  planned_pipe_length_m?: number
  proposed_connector_count?: number
  planned_outfall_count?: number
  pipe_construction_cny?: number
  outfall_construction_cny?: number
  lid_construction_cny?: number
  disposal_npv_cny?: number
  undersized_element_count?: number
}
export interface DrainageRun {
  id: string
  status: 'succeeded'
  created_at: string
  model_id: string
  model_version: string
  synthetic: boolean
  input: DrainageInput
  model: DrainageModel
  catchment_ids: string[]
  area_m2: number
  step_seconds: number
  schemes: (SchemeGeometry & { frames: DrainageFrame[]; metrics: DrainageMetrics; assessment?: DrainageSchemeAssessment })[]
  assessment?: DrainageAssessment
  recommendation: { scheme_id: SchemeId | null; text: string; rule: string }
}
export type DrainageSummary = Pick<DrainageRun, 'id' | 'created_at' | 'area_m2' | 'input' | 'recommendation'>
export interface DrainagePackage {
  id: string; name: string; version: string; dataset_id: string; flow_basis: 'assumed' | 'provided'
  manifest: { assumptions: string[]; source: string; license: string;
    planning_profile?: { format: string; basis?: string; central_outfall_node_id: string; distributed_outfall_node_ids: string[]; outfall_labels?: Record<string, string> } }
  report: { status: 'ready'; pipe_count: number; node_count: number; outfall_count: number; area_m2: number; warnings: string[]; repair?: DrainageRepairAudit }
}
export interface DrainageRepairAudit {
  engine: string
  changes: { file: string; object_id: string; field: string; before: unknown; after: unknown; rule: string; description: string; evidence: unknown }[]
  notes: { object_id: string; field: string; reason: string }[]
}
