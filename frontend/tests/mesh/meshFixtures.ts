import type { MeshGlobalState, MeshOverview } from "@/types/mesh";

// The parts of the mesh overview the tested components read. The rest of the shape is left
// out on purpose, so a component reading more fails loudly in its test.
export function makeOverview(fields: Partial<MeshOverview> = {}): MeshOverview {
	return {
		enabled: true,
		paused: false,
		run_wanted: true,
		global_enabled: false,
		display_name: "Living room",
		public_key: "ab".repeat(32),
		retired_key: null,
		pending_revocations: 0,
		port: { configured: 5078 },
		meshes: [],
		...fields,
	} as unknown as MeshOverview;
}

// Global mesh state with custom serving caps. Connection caps have a ceiling and null is
// the ceiling itself, the upload rate has no ceiling and null is unlimited.
export function makeGlobalState(
	fields: {
		mode?: "auto" | "custom";
		peers?: number | null;
		torrents?: number | null;
		upload?: number | null;
		measure?: MeshGlobalState["serve_limits"]["measure"];
	} = {},
): MeshGlobalState {
	return {
		serve_caps: {
			global_serve_max_peers: {
				value: fields.peers === undefined ? 4 : fields.peers,
				min: 1,
				max: 16,
			},
			global_serve_max_torrents: {
				value: fields.torrents === undefined ? 3 : fields.torrents,
				min: 1,
				max: 20,
			},
			global_serve_upload_kib: {
				value: fields.upload === undefined ? 512 : fields.upload,
				min: 16,
				max: 102400,
			},
		},
		serve_limits: {
			mode: fields.mode ?? "custom",
			measure: fields.measure ?? null,
		},
	} as unknown as MeshGlobalState;
}
