import api from "../api";

// The public identity apps use to recognise this server at any address.
export interface ServerIdentity {
	serverId: string;
	name: string;
	version: string;
	localAddresses: string[];
	publicAddress: string | null;
	// The .local name the server answers to at home, such as kinora.local. Null while it announces none.
	localHost: string | null;
	// The root certificate the local addresses are served under, which apps pin, and the
	// lowercase hex SHA-256 of it. Null while the server cannot read it.
	rootCertificate: string | null;
	rootCertificateSha256: string | null;
}

// The Network settings section, for administrators.
export interface NetworkSettings {
	serverId: string;
	// Empty when the name is the default.
	name: string;
	defaultName: string;
	// The domain Caddy serves, empty for none.
	publicAddress: string;
	// The name before .local, empty when it is the default.
	localName: string;
	defaultLocalName: string;
	// The .local name in use, which ends in a number when another server has the name.
	localHost: string | null;
	cloudflareTokenSet: boolean;
	localAddresses: string[];
	announcerRunning: boolean;
	announcerSupported: boolean;
	rootCertificateSha256: string | null;
	// Docker network gateways among the addresses recent sign-ins came from.
	gatewayAddresses: string[];
	// True when every client address the server sees is a Docker network gateway.
	onlyGatewayAddresses: boolean;
}

// A SHA-256 fingerprint in groups of four uppercase hex digits, the way the TV app shows it.
export function formatFingerprint(sha256: string): string[] {
	const text = sha256.toUpperCase();
	const groups: string[] = [];
	for (let index = 0; index < text.length; index += 4)
		groups.push(text.slice(index, index + 4));
	return groups;
}

export interface NetworkSettingsUpdate {
	name?: string;
	publicAddress?: string;
	localName?: string;
	// An empty string removes the saved token.
	cloudflareToken?: string;
}

// Where the domain's DNS records point. internet is a public address, home a local one.
export type DomainScope = "internet" | "home" | "unresolved";

// The router port mapping the server keeps over UPnP.
export type PortMappingState =
	| "off"
	| "mapped"
	| "unavailable"
	| "taken"
	| "refused";

// The domain, port and certificate checks for the saved public address.
export interface NetworkAccess {
	host: string | null;
	dns: {
		scope: DomainScope;
		addresses: string[];
		// This server's public IPv4 address, read when the domain points at the internet.
		publicAddress: string | null;
		// Null when it could not be compared.
		pointsHere: boolean | null;
	} | null;
	port: {
		mapping: {
			state?: PortMappingState;
			error?: string | null;
			externalAddress?: string | null;
		};
		// Whether port 443 answered at the public address from inside. Null when not tested.
		answers: boolean | null;
	};
	certificate: {
		kind: "public" | "kinora" | "none";
		issuer: string | null;
		expiresAt: string | null;
		// Why a Let's Encrypt certificate could not be issued, in plain words.
		failure: string | null;
	} | null;
	cloudflare?: {
		tokenSet: boolean;
		record: {
			state: "current" | "updated" | "failed";
			error: string | null;
			address: string | null;
			previous?: string | null;
		} | null;
	};
}

// The public address as the server itself resolves and reaches it.
export interface PublicAddressCheck {
	publicAddress: string | null;
	host: string | null;
	ipv4: string[];
	ipv6: string[];
	resolves: boolean;
	answers: boolean;
	sameServer: boolean;
	detail: string;
}

// The public address as this browser reaches it.
export type BrowserCheck = "sameServer" | "otherServer" | "unreachable";

export const SERVER_IDENTITY_QUERY_KEY = ["server", "identity"];
export const NETWORK_SETTINGS_QUERY_KEY = ["server", "network"];
export const NETWORK_ACCESS_QUERY_KEY = ["server", "network", "access"];
// The root certificate download, a plain link so the browser saves the file.
export function rootCertificateUrl(): string {
	return `${api.defaults?.baseURL ?? ""}/server/root-certificate`;
}

export async function getServerIdentity(): Promise<ServerIdentity> {
	return (await api.get<ServerIdentity>("/server/identity")).data;
}

export async function getNetworkSettings(): Promise<NetworkSettings> {
	return (await api.get<NetworkSettings>("/server/network")).data;
}

export async function updateNetworkSettings(
	update: NetworkSettingsUpdate,
): Promise<NetworkSettings> {
	return (await api.put<NetworkSettings>("/server/network", update)).data;
}

export async function getNetworkAccess(): Promise<NetworkAccess> {
	return (await api.get<NetworkAccess>("/server/network/access")).data;
}

export async function checkPublicAddress(
	publicAddress?: string,
): Promise<PublicAddressCheck> {
	return (
		await api.post<PublicAddressCheck>("/server/network/check", {
			publicAddress: publicAddress ?? null,
		})
	).data;
}

// Reads the identity at the public address from this browser, which may be on another
// network than the server. The identity route allows any origin.
export async function checkFromBrowser(
	publicAddress: string,
	serverId: string,
	timeoutMs = 8000,
): Promise<BrowserCheck> {
	const controller = new AbortController();
	const timer = setTimeout(() => controller.abort(), timeoutMs);
	try {
		const response = await fetch(
			`${publicAddress.replace(/\/+$/, "")}/api/v1/server/identity`,
			{ signal: controller.signal, cache: "no-store" },
		);
		if (!response.ok) return "unreachable";
		const body = (await response.json()) as Partial<ServerIdentity>;
		return body.serverId === serverId ? "sameServer" : "otherServer";
	} catch {
		return "unreachable";
	} finally {
		clearTimeout(timer);
	}
}
