"""Form 4 filings in the layout EDGAR uses. Test data only: every person and company is made up."""

from __future__ import annotations

from datetime import date


def form4(
    *,
    code: str = "P",
    owner: int = 501,
    title: str = "Chief Executive Officer",
    shares: float = 10_000,
    price: float = 41.25,
    held_after: float = 60_000,
    traded: date = date(2026, 3, 2),
    planned: bool = False,
    document_type: str = "4",
) -> bytes:
    return f"""<SEC-DOCUMENT>0000000001-26-000001.txt : 20260304
<SEC-HEADER>CONFORMED SUBMISSION TYPE: 4</SEC-HEADER>
<DOCUMENT>
<TYPE>4
<TEXT>
<XML>
<?xml version="1.0"?>
<ownershipDocument>
  <schemaVersion>X0508</schemaVersion>
  <documentType>{document_type}</documentType>
  <periodOfReport>{traded}</periodOfReport>
  <aff10b5One>{int(planned)}</aff10b5One>
  <issuer>
    <issuerCik>0000000001</issuerCik>
    <issuerName>Demo Test Data Inc</issuerName>
    <issuerTradingSymbol>DEMO</issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId>
      <rptOwnerCik>{owner:010d}</rptOwnerCik><rptOwnerName>Example Pat {owner}</rptOwnerName>
    </reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>0</isDirector><isOfficer>1</isOfficer>
      <officerTitle>{title}</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>{traded}</value></transactionDate>
      <transactionCoding>
        <transactionFormType>4</transactionFormType>
        <transactionCode>{code}</transactionCode>
      </transactionCoding>
      <transactionAmounts>
        <transactionShares><value>{shares}</value></transactionShares>
        <transactionPricePerShare><value>{price}</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <postTransactionAmounts>
        <sharesOwnedFollowingTransaction><value>{held_after}</value></sharesOwnedFollowingTransaction>
      </postTransactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
</XML>
</TEXT>
</DOCUMENT>
</SEC-DOCUMENT>""".encode()
