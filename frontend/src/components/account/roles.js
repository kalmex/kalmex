// Which roles can change business settings. The backend enforces this permission.
const RANK = { member: 0, admin: 1, owner: 2 }

export function canManage(myRole) { return RANK[myRole] >= RANK.admin }
