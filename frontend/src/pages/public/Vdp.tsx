import { useEffect } from "react";
import "../../styles/Vdp.css";

const SITE = "test-bicma.systems.gov.bt";
const CONTACT = "cirt@btcirt.bt";

export function Vdp() {
  useEffect(() => { document.title = "Vulnerability Disclosure Policy"; }, []);
  return (
    <article className="vdp" aria-labelledby="vdp-title">
      <h1 id="vdp-title">Vulnerability Disclosure Policy</h1>

      <h2>Objective</h2>
      <p>GovTech Agency is committed to ensuring the security and resilience of government digital infrastructure, maintaining system availability, and protecting public information from unauthorized access or disclosure.</p>
      <p>This Vulnerability Disclosure Policy (VDP) provides clear guidance to security researchers on the responsible identification and reporting of security vulnerabilities. Researchers who act in good faith and adhere strictly to the provisions of this policy will not be subject to legal action. Please note that the GovTech Agency does not provide financial compensation for the discovery or reporting of potential or confirmed vulnerabilities.</p>

      <h2>Scope</h2>
      <p>This policy applies exclusively to the public-facing and internet-accessible systems and services under:</p>
      <ul><li><strong>{SITE}</strong></li></ul>
      <p><strong>Without written permission, assessments are limited to vulnerabilities and exposures identified through normal browsing and inspection, including the review of publicly accessible information and public source code.</strong></p>

      <h2>Out of Scope</h2>
      <p>The following are not authorized:</p>
      <ul>
        <li>Reports from automated tools or scans.</li>
        <li>Denial of Service (DoS/DDoS): activities intended to degrade, disrupt, or impair the availability or performance of systems or services. This includes excessive traffic generation and/or resource exhaustion.</li>
        <li>Attempts to gain unauthorized physical access to facilities (e.g., tailgating, testing open doors).</li>
        <li>Social engineering attacks such as phishing, vishing, or impersonation.</li>
        <li>Red-team or full-scope penetration testing: simulated attacks that involve unauthorized access, lateral movement, or exploitation of production systems.</li>
        <li>Uploading or using malware, backdoors, webshells, or similar weaponized tools.</li>
        <li>Unauthorized account access to access, modify, or reset accounts that do not belong to you.</li>
        <li>Taking advantage of the vulnerability or problem discovered by downloading more data than necessary to demonstrate the vulnerability, or data modification or destruction. Any effort to alter, delete, or corrupt data may result in legal consequences.</li>
        <li>Disclosure of known public files or directories.</li>
        <li>Reports of the “use of outdated software” that was identified on a legacy version when the system has since been upgraded to the latest secure version. Outdated software means one version lower than the latest stable release.</li>
        <li>Previously known vulnerable libraries without a working Proof-of-Concept.</li>
      </ul>

      <h2>How to Report a Vulnerability</h2>
      <p>If you have discovered an in-scope vulnerability, please report it to us at <a href={`mailto:${CONTACT}`}><strong>{CONTACT}</strong></a>. To help us efficiently triage the issue, your report should include:</p>
      <ol>
        <li>The specific location of the vulnerability, a description of its potential impact if exploited, and any relevant CVEs (Common Vulnerabilities and Exposures).</li>
        <li>All technical information and steps required to reproduce the issue.</li>
        <li>Supporting evidence, such as screenshots. Any exploit code must be clearly labeled and handled cautiously to prevent unintended exposure.</li>
        <li>Your contact details (email address or mobile number) so our team can reach out for necessary clarifications.</li>
      </ol>
      <p>The GovTech Agency is committed to the timely correction of vulnerabilities. We ask that security researchers refrain from publicly sharing information about discovered vulnerabilities after receiving our acknowledgment of your report.</p>

      <h2>What to Expect From Us</h2>
      <ul>
        <li>The GovTech Agency will confirm the existence of the reported vulnerability within five (5) working days.</li>
        <li>Upon validation, the vulnerability report will be shared with the appropriate system owners for remediation.</li>
        <li>The reporter will be kept informed throughout the internal investigation and, if applicable, the remediation process.</li>
        <li><strong>Researchers who act in good faith and want to conduct detailed research on any government domain must request registration and approval for the conduct at {CONTACT}.</strong></li>
      </ul>
    </article>
  );
}
