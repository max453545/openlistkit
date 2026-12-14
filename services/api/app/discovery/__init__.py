from app.discovery.crawler import CrawlResult, extract_website
from app.discovery.directories import (
    BaseDirectoryConnector,
    DirectoryCompanyRecord,
    DirectoryRegistry,
    GitHubOrgConnector,
    OpenCorporatesConnector,
    SECEdgarConnector,
)
from app.discovery.email_patterns import permute_emails, split_full_name
from app.discovery.waterfall import (
    ApolloAdapter,
    HunterAdapter,
    PDLAdapter,
    ProspeoAdapter,
    WaterfallContact,
    WaterfallProvider,
    WaterfallRouter,
)

__all__ = [
    "CrawlResult",
    "extract_website",
    "BaseDirectoryConnector",
    "DirectoryCompanyRecord",
    "DirectoryRegistry",
    "GitHubOrgConnector",
    "OpenCorporatesConnector",
    "SECEdgarConnector",
    "permute_emails",
    "split_full_name",
    "ApolloAdapter",
    "HunterAdapter",
    "ProspeoAdapter",
    "PDLAdapter",
    "WaterfallContact",
    "WaterfallProvider",
    "WaterfallRouter",
]
