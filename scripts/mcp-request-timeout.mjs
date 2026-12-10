const DEFAULT_SERVER_TIMEOUT_SECONDS = 180;
const DEFAULT_TRANSPORT_GRACE_SECONDS = 45;

function finiteNumber(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function clamp(value, minimum, maximum) {
  return Math.max(minimum, Math.min(value, maximum));
}

export function requestTimeoutConfig(argumentsValue = {}, environment = process.env) {
  const requested = finiteNumber(argumentsValue?.timeout_seconds);
  const configuredServer = finiteNumber(environment.BLENDER_BRIDGE_TIMEOUT);
  const configuredClient = finiteNumber(environment.BLENDER_MCP_CLIENT_TIMEOUT_SECONDS);
  const configuredGrace = finiteNumber(environment.BLENDER_MCP_CLIENT_GRACE_SECONDS);
  const serverTimeoutSeconds = clamp(
    requested ?? configuredServer ?? DEFAULT_SERVER_TIMEOUT_SECONDS,
    5,
    1800,
  );
  const graceSeconds = clamp(
    configuredGrace ?? DEFAULT_TRANSPORT_GRACE_SECONDS,
    5,
    300,
  );
  const minimumClientSeconds = serverTimeoutSeconds + graceSeconds;
  const clientTimeoutSeconds = clamp(
    Math.max(configuredClient ?? 0, minimumClientSeconds),
    minimumClientSeconds,
    2100,
  );
  const clientTimeoutMs = Math.ceil(clientTimeoutSeconds * 1000);
  return {
    requestedTimeoutSeconds: requested,
    serverTimeoutSeconds,
    transportGraceSeconds: graceSeconds,
    clientTimeoutMs,
    requestOptions: {
      timeout: clientTimeoutMs,
      resetTimeoutOnProgress: true,
      maxTotalTimeout: clientTimeoutMs,
    },
  };
}

