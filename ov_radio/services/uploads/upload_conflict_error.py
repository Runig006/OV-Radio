# The offset the client has is not the one of the file, or another request took the upload over
class UploadConflictError(Exception):
    pass
