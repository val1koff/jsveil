import { http } from "./http.js";

const userUrl = (userId) => `/users/${userId}`;

export const listUsers = (page) => http.get(`/users?page=${page}&limit=50`);
export const getUser = (userId) => http.get(userUrl(userId));
export const updateRole = (userId, role) => http.patch(`${userUrl(userId)}/role`, { role, notify: true });
export const removeUser = (user) => http.remove("/users/" + user.id);
