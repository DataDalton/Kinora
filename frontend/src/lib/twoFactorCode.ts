// Code lengths the backend sends with a 2FA prompt or the TOTP status.
export interface TwoFactorCodeLengths {
	totpCodeLength: number;
	backupCodeLength: number;
}

/**
 * Typed input reduced to the characters either code form can hold. Authenticator codes are
 * digits and backup codes are uppercase hex, so both fit the uppercase hex alphabet.
 */
export function normalizeTwoFactorInput(
	value: string,
	lengths: TwoFactorCodeLengths,
): string {
	return value
		.toUpperCase()
		.replace(/[^0-9A-F]/g, "")
		.slice(0, Math.max(lengths.totpCodeLength, lengths.backupCodeLength));
}

// True when the code has the shape of an authenticator code or a backup code.
export function isCompleteTwoFactorCode(
	code: string,
	lengths: TwoFactorCodeLengths,
): boolean {
	return (
		(code.length === lengths.totpCodeLength && /^[0-9]+$/.test(code)) ||
		code.length === lengths.backupCodeLength
	);
}
