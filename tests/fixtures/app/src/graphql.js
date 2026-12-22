const TEAM_QUERY = `
  query TeamMembers($teamId: ID!, $first: Int) {
    team(id: $teamId) { id members(first: $first) { email role } }
  }
`;

export const teamMembers = (teamId) =>
  fetch("/graphql", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query: TEAM_QUERY, variables: { teamId, first: 20 } }),
  });
