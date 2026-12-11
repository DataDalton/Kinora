import type { PortState } from "@/types/downloads";

export interface MeshNodeStatus {
	running: boolean;
	host: string | null;
	port: number | null;
	error: string | null;
}

export interface MeshPortStatus {
	configured: number | null;
	open: boolean;
	mode: "automatic" | "manual" | null;
	// Whether the port works from outside, and the reason when it does not.
	state?: PortState | null;
	error?: string | null;
}

export interface MeshSummary {
	id: number;
	name: string;
	pending: boolean;
	join_error: string | null;
	is_admin: boolean;
	is_owner: boolean;
	is_coowner: boolean;
	// This instance's key no longer belongs to the mesh, after a removal or ending the key.
	key_ended: boolean;
	// A forget request is on its way before the mesh is left.
	leaving: boolean;
	member_count: number;
	online_count: number;
}

// The previous key after a rotation or after ending the key, kept for a while.
export interface MeshRetiredKey {
	public_key: string;
	reason: "rotated" | "revoked";
	retired_at: string;
}

// Every share and use switch and use choice, by its mesh_settings column. The columns come
// from feature_switches in the overview.
export type MeshFeatures = Record<string, boolean>;

// One record kind or use choice with its label and the columns its share and use switches set.
export interface MeshFeatureSwitch {
	kind: string;
	label: string;
	share: string | null;
	use: string | null;
}

// One value the backend offers for a choice, with the text the page shows.
export interface MeshOption {
	value: string;
	label: string;
}

// The bounds of one number the backend accepts.
export interface MeshBounds {
	min: number;
	max: number;
}

// off, or a value for the invite meshes. The backend lists the values in mesh/reports.py.
export type MeshPeerMode = string;

// off, or a value for the invite meshes or the invite meshes and the global mesh, from
// global_mode_options in the overview.
export type MeshGlobalMode = string;

// Whether the have list is shared and whether members are added as peers to downloads.
export interface MeshPeerModes {
	have_mode: MeshPeerMode;
	peers_mode: MeshGlobalMode;
}

// What seed help may use, one of seed_help_scopes from the serving state.
export type MeshSeedHelpScope = string;

// Whether members may download from this instance, upload slot raising, and seed help with its caps and stop rule.
export interface MeshServeSettings {
	serve_mode: MeshGlobalMode;
	raise_upload_slots: boolean;
	seed_help_mode: MeshPeerMode;
	seed_help_scope: MeshSeedHelpScope;
	seed_help_rare: boolean;
	seed_help_max_torrents: number;
	// Null is no cap.
	seed_help_upload_cap_gb: number | null;
	seed_help_stop_hours: number | null;
	seed_help_stop_ratio: number | null;
	// One of seed_help_stop_actions from the serving state.
	seed_help_stop_action: string;
}

// Bytes this instance uploaded to and downloaded from one member over the fairness window.
export interface MeshMemberBalance {
	uploaded: number;
	downloaded: number;
}

// One transfer between this instance and a member right now.
export interface MeshTransfer {
	info_hash: string;
	title: string | null;
	public_key: string;
	name: string | null;
	bps: number;
}

// A torrent whose upload limit or the upload slots were raised for members, with the values before and now.
export interface MeshUploadRaise {
	subject: string;
	title: string | null;
	previous: Record<string, number>;
	applied: Record<string, number>;
	raised_at: string;
}

export type MeshSeedHelpState =
	| "queued"
	| "fetching"
	| "checking"
	| "seeding"
	| "stopped"
	| "off"
	| "removed"
	| "failed";

// A torrent seed help resumed or re-added from the library, or tried to.
export interface MeshSeedHelpEntry {
	info_hash: string;
	title: string | null;
	state: MeshSeedHelpState;
	// The state in words, from the backend.
	state_label: string;
	// Null when the row has nothing to add beyond its state label.
	detail: string | null;
	// resume is a torrent still in qBittorrent that seed help resumed.
	reason: "request" | "rare" | "resume";
	size: number | null;
	uploaded: number;
	requested_at: string;
	seeding_at: string | null;
	ended_at: string | null;
	save_path: string | null;
	mesh_name: string | null;
	requested_by: string | null;
}

export interface MeshServingState {
	uploading: MeshTransfer[];
	downloading: MeshTransfer[];
	raised: MeshUploadRaise[];
	seed_help: MeshSeedHelpEntry[];
	seed_help_scope: MeshSeedHelpScope;
	seed_help_scopes: MeshOption[];
	seed_help_stop_actions: MeshOption[];
	// Bounds of the seed help caps and stop rule, by column.
	seed_help_bounds: Record<
		| "seed_help_max_torrents"
		| "seed_help_upload_cap_gb"
		| "seed_help_stop_hours"
		| "seed_help_stop_ratio",
		MeshBounds
	>;
	fairness_days: number;
}

// What this instance measured about a member, for ordering peer intros.
export interface MeshMemberSpeed {
	down_bps: number | null;
	down_at: string | null;
	ping_ms: number | null;
	ping_at: string | null;
	probe_bps: number | null;
	probe_at: string | null;
	probe_error: string | null;
}

// How long a member's search counts in the search cache, and whether interactive searches use it.
export interface MeshSearchCacheSettings {
	hours: number;
	manual: boolean;
	min_hours: number;
	max_hours: number;
}

export interface MeshOverview {
	// Whether the mesh runs. It runs while this instance is in a mesh or the global mesh, unless paused.
	enabled: boolean;
	paused: boolean;
	// Whether there is a mesh or the global mesh for it to run, paused or not.
	run_wanted: boolean;
	global_enabled: boolean;
	display_name: string | null;
	public_key: string | null;
	retired_key: MeshRetiredKey | null;
	// Ends of keys this instance rotated away from, signed at rotation time and not sent yet.
	pending_revocations: number;
	node: MeshNodeStatus;
	port: MeshPortStatus;
	features: MeshFeatures;
	feature_switches: MeshFeatureSwitch[];
	peers: MeshPeerModes;
	// The values past off that mesh peers and serving may take.
	global_mode_options: MeshOption[];
	serve: MeshServeSettings;
	search_cache: MeshSearchCacheSettings;
	meshes: MeshSummary[];
}

export interface MeshMember {
	public_key: string;
	name: string | null;
	is_admin: boolean;
	is_owner: boolean;
	is_self: boolean;
	online: boolean;
	last_seen_at: string | null;
	revoked: boolean;
	is_coowner: boolean;
	rotated_to: string | null;
	speed?: MeshMemberSpeed | null;
	// The member shares its have list and qBittorrent address in this mesh.
	shares_peers?: boolean;
	have_count?: number;
	// The member lets members download from it, and re-adds releases from its library.
	serves?: boolean;
	reseeds?: boolean;
	// What this instance uploaded to and downloaded from the member, and the speeds right now.
	fairness?: MeshMemberBalance | null;
	live?: { up?: number; down?: number } | null;
}

export interface MeshInvite {
	id: number;
	max_uses: number;
	uses: number;
	expires_at: string;
	created_at: string;
}

export interface MeshDetail {
	id: number;
	name: string;
	members: MeshMember[];
	invites: MeshInvite[];
	self_is_owner: boolean;
	self_is_coowner: boolean;
	// Members that run another major protocol version and need to update Kinora to keep syncing.
	members_need_update: number;
}

// One mesh's own choice for a record kind or an indexer. null follows the global setting.
export interface MeshKindSharing {
	kind: string;
	label: string;
	// A choice about using what members publish rather than sharing.
	use_only: boolean;
	global: boolean;
	override: boolean | null;
	effective: boolean;
}

export interface MeshIndexerOverride {
	indexer: string;
	kind: "builtin" | "custom";
	locked: boolean;
	global: boolean;
	override: boolean | null;
	effective: boolean;
}

export interface MeshSharingChoices {
	kinds: MeshKindSharing[];
	indexers: MeshIndexerOverride[];
}

export interface MeshPreviewEntry {
	kind: string;
	hash: string | null;
	site: string | null;
}

export interface MeshPreviewKind {
	kind: string;
	label: string;
	share: boolean;
	global_share: boolean;
	would_share: number;
	kept_private: number;
	sample: MeshPreviewEntry[];
	kept_sample: MeshPreviewEntry[];
	sent: number;
	kept_private_logged: number;
}

// Release fact bundles this instance wrote, kept back, or still has to send.
export interface MeshReleaseFactsPreview {
	share: boolean;
	global_share: boolean;
	use: boolean;
	bundles: number;
	entries: number;
	kept_bundles: number;
	kept_entries: number;
	pending: number;
	pending_bundles: number;
	received: number;
	sent: number;
	sample: MeshPreviewEntry[];
	seeders: {
		share: boolean;
		global_share: boolean;
		bundles: number;
		entries: number;
		sent: number;
	};
}

// The shared work this instance would take part in, and its current records.
export interface MeshWorkPreview {
	proactive: {
		share: boolean;
		global_share: boolean;
		titles: number;
		members: number;
		records: number;
		sent: number;
	};
	rss: {
		share: boolean;
		global_share: boolean;
		feeds: string[];
		members: number;
		records: number;
		kept: number;
	};
	search: {
		share: boolean;
		global_share: boolean;
		use: boolean;
		records: number;
		entries: number;
		kept: number;
		pending: number;
		received: number;
		sent: number;
		sample: MeshPreviewEntry[];
	};
}

// The have list, mesh peers, confirmations and speed facts this instance would share.
export interface MeshDownloadsPreview {
	have: {
		share: boolean;
		mode: MeshPeerMode;
		records: number;
		entries: number;
		kept: number;
		address: boolean;
		received_members: number;
		received_entries: number;
		sent: number;
	};
	peers: { use: boolean; mode: MeshPeerMode };
	confirmations: {
		share: boolean;
		global_share: boolean;
		records: number;
		kept: number;
		received: number;
		sent: number;
	};
	speeds: {
		share: boolean;
		global_share: boolean;
		records: number;
		kept: number;
		received: number;
		sent: number;
	};
}

// Release truth, title matches or subtitle facts this instance would share.
export interface MeshInsightKindPreview {
	share: boolean;
	global_share: boolean;
	use: boolean;
	records: number;
	kept: number;
	received: number;
	sent: number;
	sample: MeshPreviewEntry[];
}

export interface MeshInsightPreview {
	truth: MeshInsightKindPreview;
	title_matches: MeshInsightKindPreview;
	subtitles: MeshInsightKindPreview;
	// Absent from servers without skip markers and subtitle delays.
	markers?: MeshInsightKindPreview;
	subtitle_offsets?: MeshInsightKindPreview;
	reputation: { use: boolean };
	hints: { use: boolean };
}

// What members agree a release's files hold, and where that differs from its title.
export interface MeshTruthHint {
	verified: string | null;
	mismatches: string[];
	members: number;
}

// How many members matched an unusual release name to the searched item by hand.
export interface MeshTitleMatchHint {
	members: number;
}

// A subtitle members matched to a release. Facts only, never the subtitle itself.
export interface MeshSubtitleFact {
	language: string;
	language_name: string;
	provider: string;
	subject: string;
	sync: "hash" | "release" | "title" | "bundled";
	sync_label: string;
	members: number;
}

// The mesh reputation of an uploader or a release group, from what members reported.
export interface MeshReputationEntry {
	kind: "uploader" | "group";
	name: string;
	site: string | null;
	level: "good" | "bad";
	good: number;
	bad: number;
	malware_confirmed: boolean;
	members: number;
	trusted: boolean;
	can_add: boolean;
}

export interface MeshReleaseReputation {
	uploader: MeshReputationEntry | null;
	group: MeshReputationEntry | null;
}

// A release members have that scores higher under this instance's profile than the file it has.
export interface MeshReleaseHint {
	media_type: "movie" | "show" | "anime";
	media_id: number;
	item_title: string;
	season: number | null;
	episode: number | null;
	// The episodes of a season pack this instance has, null for a single episode or a movie.
	episodes?: number | null;
	info_hash: string;
	release_title: string;
	release_quality: string | null;
	size: number | null;
	site: string | null;
	members: number;
	verified: MeshTruthHint | null;
	current_title: string;
	current_quality: string | null;
	score: number;
	current_score: number;
	gain: number;
}

export interface MeshPreview {
	enabled: boolean;
	mesh_id: number | null;
	meshes: number;
	kinds: MeshPreviewKind[];
	releases: {
		count: number;
		by_site: { site: string; count: number }[];
		sample: MeshPreviewEntry[];
	};
	release_facts: MeshReleaseFactsPreview;
	work: MeshWorkPreview;
	downloads?: MeshDownloadsPreview;
	insight?: MeshInsightPreview;
}

export interface MeshKeyResult {
	success: boolean;
	public_key: string;
	meshes: number;
	// Membership records the new key signed again after a rotation.
	resigned?: number;
}

// Old keys ended by publishing their kept revocations, and the meshes they were ended in.
export interface MeshRevokeRetiredResult {
	success: boolean;
	keys: number;
	meshes: number;
}

export type MeshActivityEvent =
	| "sent"
	| "received"
	| "kept_private"
	| "rejected"
	| "system";

export interface MeshActivityEntry {
	id: number;
	event: MeshActivityEvent;
	kind: string | null;
	detail: string | null;
	created_at: string;
	mesh_name: string | null;
}

// How many other members report a built-in site down or blocked.
export interface MeshIndexerStatus {
	down: number;
	blocked: number;
	// Global mesh nodes reporting the same, set only once enough of them agree.
	global_down?: number;
	global_blocked?: number;
}

export interface MeshIndexerSharing {
	indexer: string;
	kind: "builtin" | "custom";
	locked: boolean;
	share: boolean;
	mesh_status?: MeshIndexerStatus | null;
}

// Where a search result known only from mesh members came from.
export interface MeshReleaseOrigin {
	// The site the member named, which Kinora never treats as trusted.
	site: string | null;
	members: number;
	member?: string | null;
	mesh?: string | null;
}

// How many other members imported a search result for the item, or found it failed or wrong.
export interface MeshConfirmations {
	confirmed: number;
	failed: number;
	wrong: number;
}

// The average speed and time other members downloaded a search result in.
export interface MeshSpeedHint {
	speed: number;
	seconds: number;
	members: number;
}

// A mesh malware report on a search result, counted across other members.
export interface MeshMalwareReport {
	reporters: number;
	// Global mesh nodes that reported it, set only when some did.
	global_reporters?: number;
	reasons: ("executable" | "fake")[];
	// The state of Kinora's own check of the torrent's file list.
	verification: "confirmed" | "unconfirmed" | "pending";
	// Members whose report of executable files the check contradicted.
	contradicted: number;
}

// The backup choices in mesh_settings. backup_store keeps the settings copy with friends.
export interface MeshBackupSettings {
	backup_store: boolean;
	backup_hold: boolean;
	backup_hold_cap_kb: number;
	backup_include_key: boolean;
}

// A member that holds, or was sent, this instance's backup.
export interface MeshBackupHolder {
	public_key: string;
	name: string;
	// Whether it confirmed holding the newest backup.
	current: boolean;
	confirmed_at: string | null;
	// Why it refused the newest backup, when it did.
	refused: string | null;
}

// A backup this instance holds for a member. Only that member can read it.
export interface MeshHeldBackup {
	owner_key: string;
	name: string;
	mesh_name: string | null;
	serial: number;
	size: number;
	stored_at: string;
	expires_at: string;
}

export interface MeshBackupState {
	settings: MeshBackupSettings;
	own: {
		serial: number;
		size: number;
		includes_key: boolean;
		created_at: string;
		holders: MeshBackupHolder[];
	} | null;
	fetch: {
		requested_at: string | null;
		fetched_at: string | null;
		serial: number | null;
		size: number | null;
		holder: string | null;
	} | null;
	held: MeshHeldBackup[];
	held_bytes: number;
	limits: {
		max_blob: number;
		min_password: number;
		keep_days: number;
		hold_cap_kb_min: number;
		hold_cap_kb_max: number;
	};
	included: string[];
	left_out: string[];
}

// A new backup, with the file to keep and the size of the copy members hold.
export interface MeshBackupMade {
	filename: string;
	backup: string;
	serial: number;
	size: number;
	file_size: number;
	rows: number;
	includes_key: boolean;
}

// What opening a backup file did. installed is the meshes queued to rejoin, or null when the key was not installed.
export interface MeshBackupImport {
	serial: number;
	made: number;
	owner: string;
	identity: {
		public_key: string | null;
		applies: boolean;
		reason: string | null;
		meshes?: number;
	} | null;
	installed: number | null;
	fetch_requested: boolean;
	rows: number;
}

export type MeshRestoreSource = "own" | "members" | "file";

// One row a restore adds or changes, named by the columns that name it on any instance.
export interface MeshRestoreRow {
	key: (string | number | null)[];
	values: Record<string, unknown>;
	before?: Record<string, unknown>;
}

export interface MeshRestoreTable {
	table: string;
	label: string;
	keys: string[];
	added: MeshRestoreRow[];
	changed: MeshRestoreRow[];
	same: number;
}

export interface MeshRestorePreview {
	serial: number;
	made: number;
	owner: string;
	plan: {
		tables: MeshRestoreTable[];
	};
	// Repeated by the confirmation, so exactly the previewed plan is applied.
	digest: string;
	left_out: string[];
}

export interface MeshRestoreResult {
	added: number;
	changed: number;
	skipped: string[];
}

// One member in the health view, with what this instance measured about it.
export interface MeshHealthMember {
	public_key: string;
	name: string | null;
	meshes: string[];
	last_seen_at: string | null;
	connected: boolean;
	online: boolean;
	links: number;
	connected_since: string | null;
	latency_ms: number | null;
	// link is the ping time of the open connection, ping the last one the peers task kept.
	latency_source: "link" | "ping" | null;
	probe_bps: number | null;
	down_bps: number | null;
	uploaded: number;
	downloaded: number;
	// Downloaded from the member less uploaded to it.
	balance: number;
	holds_backups: boolean;
	// The member's network coordinate from its node.coord record, and the latency it estimates from this instance.
	coordinates: MeshCoordinate | null;
	estimated_ms: number | null;
}

// A Vivaldi network coordinate in milliseconds, with the node's own error estimate.
export interface MeshCoordinate {
	x: number;
	y: number;
	height: number;
	error: number;
}

export interface MeshGlobalNodeCoordinate extends MeshCoordinate {
	public_key: string;
	rtt_ms: number | null;
	estimated_ms: number | null;
}

export interface MeshHealth {
	members: MeshHealthMember[];
	records: { kind: string; records: number; own: number; bytes: number }[];
	meshes: {
		id: number;
		name: string;
		kind: string;
		members: number;
		connected: number;
	}[];
	fairness_days: number;
	coordinates: {
		self: MeshCoordinate | null;
		global: MeshGlobalNodeCoordinate[];
	};
}

// What the mesh node last reported about the global mesh.
export interface MeshGlobalStatus {
	known: number;
	verified: number;
	connected: number;
	kept: number;
	max_connections: number;
	k: number;
	k_floor: number;
	k_ceiling: number;
	k_measured: boolean;
	churn_p: number;
	mean_session_seconds: number;
	return_rate: number;
	departures: number;
	shards_held: number;
	shard_count: number;
	// The share of the keyspace this node keeps, from 0 to 1.
	held_share?: number;
	records_held: number;
	own_records: number;
	storage_bytes: number;
	storage_cap_bytes: number;
	providers_held: number;
	lookups: number;
	lookups_found: number;
	average_rounds: number | null;
	busy_sent: number;
	busy_received: number;
	records_received: number;
	records_refused: number;
	records_pushed: number;
	syncs: number;
	sync_refused?: number;
	sync_splits?: number;
	providers_announced?: number;
	providers_restored?: number;
	provides_allowed?: number;
	provides_refused?: number;
	anonymous_lookups?: number;
	anonymous_served?: number;
	asks_sent?: number;
	asks_admitted?: number;
	asks_busy?: number;
	serving?: MeshGlobalServing;
	reports_fetched?: number;
	searches_fetched?: number;
	status_sent?: number;
	status_received?: number;
	status_dropped?: number;
	status_keys?: number;
	reputation_hits?: number;
	reputation_misses?: number;
	distrusted_keys?: number;
	tracker: {
		at: string | null;
		answered: number;
		trackers?: number;
		addresses: number;
	};
	coordinate: number[] | null;
}

export interface MeshGlobalShared {
	kind: string;
	label: string;
	switch: string;
	on: boolean;
}

// The node's gate for strangers downloading from this instance.
export interface MeshGlobalServing {
	on: boolean;
	torrents: number;
	admitted_now: number;
	torrents_serving: number;
	waiting: number;
	asks_admitted: number;
	asks_renewed: number;
	asks_held: number;
	asks_busy: number;
	asks_refused: number;
}

// One cap on serving strangers, with the bounds it may take.
export interface MeshGlobalCap {
	// Null is no limit.
	value: number | null;
	min: number;
	max: number;
}

export interface MeshGlobalServeCaps {
	global_serve_max_peers: MeshGlobalCap;
	global_serve_max_torrents: MeshGlobalCap;
	global_serve_upload_kib: MeshGlobalCap;
}

// What this instance did with the global mesh, per feature, from its own tables.
export interface MeshGlobalFeatures {
	provided: number;
	announced: number;
	serving: number;
	limited: number;
	peer_lookups: number;
	record_lookups: number;
	peers_added: number;
	peers_sending: number;
	checks_passed: number;
	checks_failed: number;
	keys_distrusted: number;
	search_facts: number;
	searches_shared: number;
	release_records_shared: number;
	cache_hits: number;
	malware_reports: number;
	dead_reports: number;
	status_keys: number;
}

export interface MeshGlobalState {
	enabled: boolean;
	mesh_enabled: boolean;
	store_cap_mb: number;
	min_cap_mb: number;
	max_cap_mb: number;
	shared: MeshGlobalShared[];
	status: MeshGlobalStatus | null;
	status_at: string | null;
	modes: { peers_mode: MeshGlobalMode; serve_mode: MeshGlobalMode };
	serve_caps: MeshGlobalServeCaps;
	serve_limits: MeshGlobalServeLimits;
	features: MeshGlobalFeatures;
}

// Why the automatic limits gave strangers less upload.
export type MeshServeReason =
	| "own_upload"
	| "downloading"
	| "cpu_busy"
	| "disk_busy"
	| "no_spare";

// The last automatic measurement, with the caps it gave.
export interface MeshServeMeasure {
	at: number;
	capacity_bps: number;
	total_up_bps: number;
	stranger_up_bps: number;
	own_up_bps: number;
	download_bps: number;
	downloading: boolean;
	cpu_busy: number | null;
	disk_busy: number | null;
	budget_bps: number;
	max_peers: number;
	max_torrents: number;
	upload_kib: number;
	reasons: MeshServeReason[];
}

export interface MeshGlobalServeLimits {
	mode: "auto" | "custom";
	// Null until the peers task measured, or when the last measurement is too old.
	measure: MeshServeMeasure | null;
	ceilings: { max_peers: number; max_torrents: number; upload_kib: number };
}
