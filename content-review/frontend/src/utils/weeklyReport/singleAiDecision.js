const TRUST_RULES_VERSION = 'p28f-v1'
const CLAIM_TYPES = new Set(['fact', 'inference', 'verification'])

const isObject = value => Boolean(value) && typeof value === 'object' && !Array.isArray(value)

function resolveTrustEnvelope(report, options) {
  if (isObject(options?.aiTrust)) return options.aiTrust
  if (isObject(options?.structured) && isObject(options?.trust)) {
    return {
      trustRulesVersion: options.trustRulesVersion,
      structured: options.structured,
      trust: options.trust,
    }
  }
  if (isObject(report?.aiTrust)) return report.aiTrust
  if (isObject(report?.structured) && isObject(report?.trust)) return report
  return null
}

function cloneVerifiedClaim(claim) {
  if (!isObject(claim)) return null
  if (!CLAIM_TYPES.has(claim.claimType)) return null
  if (typeof claim.text !== 'string' || !claim.text.trim()) return null
  return {
    ...claim,
    noteIds: Array.isArray(claim.noteIds) ? [...claim.noteIds] : claim.noteIds,
  }
}

function cloneActualActions(actions, verificationClaims) {
  if (!Array.isArray(actions)) return []
  const allowedActions = new Set(
    verificationClaims.map(claim => claim.text.trim()),
  )
  return actions
    .filter(item => {
      if (typeof item === 'string') return allowedActions.has(item.trim())
      return isObject(item)
        && typeof item.action === 'string'
        && allowedActions.has(item.action.trim())
    })
    .map(item => isObject(item) ? { ...item } : item)
}

function cleanLimitations(limitations) {
  if (!Array.isArray(limitations)) return []
  return limitations
    .filter(item => typeof item === 'string' && item.trim())
    .map(item => item.trim())
}

export function buildAiDecisionDataFromReport(report, options = {}) {
  const envelope = resolveTrustEnvelope(report, options)
  if (!envelope) return null

  const structured = envelope.structured
  const trust = envelope.trust
  const trustRulesVersion = envelope.trustRulesVersion
    || structured?.trustRulesVersion
    || trust?.trustRulesVersion
  if (trustRulesVersion !== TRUST_RULES_VERSION || !isObject(trust)) {
    return null
  }

  const acceptedClaims = Array.isArray(trust.acceptedClaims)
    ? trust.acceptedClaims.map(cloneVerifiedClaim).filter(Boolean)
    : []
  const limitations = cleanLimitations(trust.limitations)
  if (!acceptedClaims.length && !limitations.length) return null
  const verificationDirections = acceptedClaims.filter(claim => claim.claimType === 'verification')

  return {
    trustRulesVersion,
    facts: acceptedClaims.filter(claim => claim.claimType === 'fact'),
    inferences: acceptedClaims.filter(claim => claim.claimType === 'inference'),
    verificationDirections,
    limitations,
    nextActions: cloneActualActions(structured?.nextActions, verificationDirections),
  }
}
