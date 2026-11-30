// A permission as GET /permissions returns it, with every permission it implies already expanded by the backend.
export interface PermissionDefinition {
	name: string;
	displayName: string;
	description?: string;
	category: string;
	implies: string[];
}

/**
 * The selected permissions plus every permission they imply. The group editor shows the
 * implied ones as granted but saves only the selected ones, so opening and saving a group
 * leaves its stored permissions unchanged.
 */
export function grantedPermissions(
	selected: string[],
	definitions: PermissionDefinition[],
): Set<string> {
	const impliesByName = new Map(
		definitions.map((definition) => [definition.name, definition.implies]),
	);
	const granted = new Set(selected);
	for (const name of selected) {
		impliesByName.get(name)?.forEach((implied) => granted.add(implied));
	}
	return granted;
}
