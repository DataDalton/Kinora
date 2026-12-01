// Conversions between the JSON the backend's WebAuthn library sends and reads, where every
// binary field is base64url text, and the ArrayBuffers the browser credential API uses.

export function base64urlToBuffer(value: string): ArrayBuffer {
	const base64 = value.replace(/-/g, "+").replace(/_/g, "/");
	const padded = base64.padEnd(
		base64.length + ((4 - (base64.length % 4)) % 4),
		"=",
	);
	const binary = atob(padded);
	const bytes = new Uint8Array(binary.length);
	for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
	return bytes.buffer;
}

export function bufferToBase64url(buffer: ArrayBuffer): string {
	const bytes = new Uint8Array(buffer);
	let binary = "";
	for (let i = 0; i < bytes.length; i++)
		binary += String.fromCharCode(bytes[i]);
	return btoa(binary)
		.replace(/\+/g, "-")
		.replace(/\//g, "_")
		.replace(/=+$/, "");
}

export interface CredentialDescriptorJson {
	id: string;
	type: string;
	transports?: string[];
}

function toDescriptors(
	descriptors: CredentialDescriptorJson[] | undefined,
): PublicKeyCredentialDescriptor[] | undefined {
	return descriptors?.map((descriptor) => ({
		...descriptor,
		type: "public-key",
		id: base64urlToBuffer(descriptor.id),
		transports: descriptor.transports as
			| AuthenticatorTransport[]
			| undefined,
	}));
}

export interface RequestOptionsJson {
	challenge: string;
	rpId?: string;
	timeout?: number;
	userVerification?: UserVerificationRequirement;
	allowCredentials?: CredentialDescriptorJson[];
}

// Options for navigator.credentials.get from the sign-in options the server returned. The
// relying party id is the one the server derived from the request host.
export function toRequestOptions(
	options: RequestOptionsJson,
): PublicKeyCredentialRequestOptions {
	return {
		challenge: base64urlToBuffer(options.challenge),
		rpId: options.rpId,
		timeout: options.timeout,
		userVerification: options.userVerification,
		allowCredentials: toDescriptors(options.allowCredentials),
	};
}

export interface CreationOptionsJson {
	challenge: string;
	user: { id: string; name: string; displayName: string };
	excludeCredentials?: CredentialDescriptorJson[];
	[key: string]: unknown;
}

// Options for navigator.credentials.create from the registration options the server returned.
export function toCreationOptions(
	options: CreationOptionsJson,
): PublicKeyCredentialCreationOptions {
	return {
		...(options as unknown as PublicKeyCredentialCreationOptions),
		challenge: base64urlToBuffer(options.challenge),
		user: { ...options.user, id: base64urlToBuffer(options.user.id) },
		excludeCredentials: toDescriptors(options.excludeCredentials),
	};
}

// The JSON form of a sign-in assertion that the backend parses.
export function assertionToJson(credential: PublicKeyCredential) {
	const response = credential.response as AuthenticatorAssertionResponse;
	return {
		id: credential.id,
		rawId: bufferToBase64url(credential.rawId),
		response: {
			clientDataJSON: bufferToBase64url(response.clientDataJSON),
			authenticatorData: bufferToBase64url(response.authenticatorData),
			signature: bufferToBase64url(response.signature),
			userHandle: response.userHandle
				? bufferToBase64url(response.userHandle)
				: null,
		},
		type: credential.type,
	};
}

// The JSON form of a registration attestation that the backend parses.
export function attestationToJson(credential: PublicKeyCredential) {
	const response = credential.response as AuthenticatorAttestationResponse;
	return {
		id: credential.id,
		rawId: bufferToBase64url(credential.rawId),
		response: {
			clientDataJSON: bufferToBase64url(response.clientDataJSON),
			attestationObject: bufferToBase64url(response.attestationObject),
		},
		type: credential.type,
	};
}
