-- Schema-only reference script for creating dbo.ecommerce in Azure SQL Database.
-- This file contains NO data. It matches the verified local project41.dbo.ecommerce schema.
-- Run this only after creating your Azure SQL Database and approving data migration.

IF OBJECT_ID(N'dbo.ecommerce', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.ecommerce (
        order_id        NVARCHAR(50)  NOT NULL,
        order_date      DATE          NOT NULL,
        [year]          SMALLINT      NOT NULL,
        customer_id     NVARCHAR(50)  NOT NULL,
        product         NVARCHAR(50)  NOT NULL,
        category        NVARCHAR(50)  NOT NULL,
        quantity        TINYINT       NOT NULL,
        unit_price      MONEY         NOT NULL,
        discount        NVARCHAR(50)  NOT NULL,
        total_amount    MONEY         NOT NULL,
        payment_method  NVARCHAR(50)  NOT NULL,
        payment_status  NVARCHAR(50)  NOT NULL,
        order_status    NVARCHAR(50)  NOT NULL,
        city            NVARCHAR(50)  NOT NULL,
        revenue         MONEY         NOT NULL,
        profit          MONEY         NOT NULL,
        sales_amount    MONEY         NOT NULL,
        CONSTRAINT PK_ecommerce PRIMARY KEY (order_id)
    );

    CREATE INDEX IX_ecommerce_order_date ON dbo.ecommerce (order_date);
    CREATE INDEX IX_ecommerce_category   ON dbo.ecommerce (category);
    CREATE INDEX IX_ecommerce_city       ON dbo.ecommerce (city);
    CREATE INDEX IX_ecommerce_status     ON dbo.ecommerce (order_status, payment_method);
END;
GO

-- Recommended: Create a dedicated READ-ONLY user for the public Flask web app!
-- Replace <StrongPasswordHere> with a unique password and store it ONLY in Render env vars.
-- CREATE LOGIN commercepulse_reader WITH PASSWORD = '<StrongPasswordHere>';
-- CREATE USER commercepulse_reader FOR LOGIN commercepulse_reader;
-- ALTER ROLE db_datareader ADD MEMBER commercepulse_reader;
