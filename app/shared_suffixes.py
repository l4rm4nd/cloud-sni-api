"""Multi-tenant cloud suffixes: a name directly under one belongs to an arbitrary customer.

Extend at runtime with SHARED_SUFFIXES_EXTRA (comma separated).
"""
import os

SHARED_SUFFIXES = frozenset("""
onmicrosoft.com sharepoint.com azurewebsites.net azurefd.net azureedge.net azure-api.net
azurecontainer.io azurestaticapps.net blob.core.windows.net file.core.windows.net
queue.core.windows.net table.core.windows.net dfs.core.windows.net database.windows.net
servicebus.windows.net cloudapp.azure.com cloudapp.net trafficmanager.net
amazonaws.com cloudfront.net elasticbeanstalk.com awsapprunner.com awsglobalaccelerator.com
appspot.com cloudfunctions.net run.app web.app firebaseapp.com storage.googleapis.com
herokuapp.com herokudns.com digitaloceanspaces.com ondigitalocean.app
vercel.app netlify.app pages.dev workers.dev github.io githubusercontent.com
fly.dev onrender.com railway.app myshopify.com wixsite.com
""".split()) | frozenset(
    s.strip().lower() for s in os.getenv("SHARED_SUFFIXES_EXTRA", "").split(",") if s.strip()
)


def shared_info(domain: str) -> tuple[bool, str | None]:
    """(domain is itself a shared suffix, shared suffix the domain sits under)."""
    if domain in SHARED_SUFFIXES:
        return True, None
    labels = domain.split(".")
    for i in range(1, len(labels)):
        parent = ".".join(labels[i:])
        if parent in SHARED_SUFFIXES:
            return False, parent
    return False, None
