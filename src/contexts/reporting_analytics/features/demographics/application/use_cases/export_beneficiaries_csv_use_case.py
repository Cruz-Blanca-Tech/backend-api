import csv
import io
from typing import AsyncGenerator, Optional
from src.contexts.reporting_analytics.features.demographics.infrastructure.repositories.sql_demographics_repository import SqlDemographicsRepository
from src.contexts.security_access.domain.value_objects.role import Role
from src.contexts.core_beneficiary_management.presentation.mappers.privacy_mask import mask_full_name_for_role

class ExportBeneficiariesCsvUseCase:
    def __init__(self, repository: SqlDemographicsRepository):
        self.repository = repository

    async def execute(self, role: Optional[Role] = None) -> AsyncGenerator[str, None]:
        # Helper to convert dict to CSV string
        def dict_to_csv_row(data_dict: dict, fieldnames: list) -> str:
            output = io.StringIO()
            writer = csv.DictWriter(output, fieldnames=fieldnames, lineterminator='\n')
            writer.writerow(data_dict)
            return output.getvalue()
        
        fieldnames = ["id", "name", "gender", "age", "school", "has_document"]
        
        # Yield Header
        header = io.StringIO()
        writer = csv.DictWriter(header, fieldnames=fieldnames, lineterminator='\n')
        writer.writeheader()
        yield header.getvalue()
        
        # Get data
        data = await self.repository.get_beneficiaries_master_export()
        
        # Yield rows
        for row in data:
            cleaned_row = {k: ("" if v is None else v) for k, v in row.items()}
            if role in (Role.OPERATIVO, Role.VISUALIZADOR) and cleaned_row.get("name"):
                cleaned_row["name"] = mask_full_name_for_role(str(cleaned_row["name"]), role)
            yield dict_to_csv_row(cleaned_row, fieldnames)
